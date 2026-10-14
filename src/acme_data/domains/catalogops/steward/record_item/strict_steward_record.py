"""Strict steward records: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictStewardRecordStatus(StrEnum):
    """Where a strict steward record is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StrictStewardRecord:
    """One strict steward record, with what the planners need to act on it."""

    code: str
    label: str
    floor_value: float
    minimum: float
    score: float
    status: StrictStewardRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictStewardRecordStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StrictStewardRecordStatus) -> bool:
        match self.status:
            case StrictStewardRecordStatus.DRAFT:
                match next_:
                    case StrictStewardRecordStatus.PENDING:
                        return True
                return False
            case StrictStewardRecordStatus.PENDING:
                return next_ == StrictStewardRecordStatus.CLOSED
            case StrictStewardRecordStatus.ACTIVE:
                match next_:
                    case StrictStewardRecordStatus.SUSPENDED | StrictStewardRecordStatus.CLOSED:
                        return True
                return False
            case StrictStewardRecordStatus.SUSPENDED:
                match next_:
                    case StrictStewardRecordStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictStewardRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict steward record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_exposure(self) -> float:
        return round(self.floor_value - self.minimum, 2)

    def copy(self) -> StrictStewardRecord:
        return StrictStewardRecord(
            code=self.code,
            label=self.label,
            floor_value=self.floor_value,
            minimum=self.minimum,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_strict_steward_record(code: str, label: str) -> StrictStewardRecord:
    """Starts a strict steward record in status draft."""
    return StrictStewardRecord(
        code=code,
        label=label,
        floor_value=0.0,
        minimum=0.0,
        score=0.0,
        status=StrictStewardRecordStatus.DRAFT,
    )


class StrictStewardRecordRule(Protocol):
    """A rule a strict steward record must pass. Check returns its problems, or none."""

    def check(self, item: StrictStewardRecord) -> list[str]: ...


@dataclass
class StrictStewardRecordCodePrefixRule:
    prefix: str

    def check(self, item: StrictStewardRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictStewardRecordRequiredLabelRule:
    message: str

    def check(self, item: StrictStewardRecord) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictStewardRecordFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: StrictStewardRecord) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class StrictStewardRecordAllowedCodeRule:
    allowed: list[str]

    def check(self, item: StrictStewardRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class StrictStewardRecordValidator:
    """Runs every rule of a strict steward record."""

    rules: list[StrictStewardRecordRule]

    def validate(self, item: StrictStewardRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictStewardRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictStewardRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_steward_record_validator() -> StrictStewardRecordValidator:
    return StrictStewardRecordValidator(
        rules=[StrictStewardRecordCodePrefixRule(prefix="OPS"), StrictStewardRecordRequiredLabelRule(message="strict steward record needs a value"), StrictStewardRecordFloorValueRangeRule(min=9.6, max=2033.2), StrictStewardRecordAllowedCodeRule(allowed=[])],
    )


class StrictStewardRecordStore(Protocol):
    """Keeps strict steward records by code."""

    def find(self, code: str) -> StrictStewardRecord | None: ...

    def save(self, item: StrictStewardRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictStewardRecord]: ...


@dataclass
class MemoryStrictStewardRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictStewardRecord]
    order: list[str]

    def find(self, code: str) -> StrictStewardRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictStewardRecord) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[StrictStewardRecord]:
        out: list[StrictStewardRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_steward_record_store() -> StrictStewardRecordStore:
    return MemoryStrictStewardRecordStore(items={}, order=[])


@dataclass
class CachedStrictStewardRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictStewardRecordStore
    entries: dict[str, StrictStewardRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictStewardRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictStewardRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictStewardRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictStewardRecord]:
        return self.inner.list()


def new_cached_strict_steward_record_store(
    inner: MemoryStrictStewardRecordStore,
    ttl: int,
    clock: Clock,
) -> StrictStewardRecordStore:
    return CachedStrictStewardRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictStewardRecordQuery:
    """Selects strict steward records. Empty fields match all."""

    label: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictStewardRecord) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictStewardRecord]) -> list[StrictStewardRecord]:
        matched: list[StrictStewardRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_steward_records(
    store: StrictStewardRecordStore,
    query: StrictStewardRecordQuery,
) -> list[StrictStewardRecord]:
    return query.apply(store.list())


class StrictStewardRecordModifier(Protocol):
    """One step of the strict steward record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictStewardRecord, value: float) -> float: ...


@dataclass
class LabelStrictStewardRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: StrictStewardRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingStrictStewardRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictStewardRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedStrictStewardRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictStewardRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictStewardRecordMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: StrictStewardRecord, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class StrictStewardRecordEngine:
    """Runs the strict steward record steps in order and keeps a trace of each."""

    steps: list[StrictStewardRecordModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictStewardRecord) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictStewardRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_steward_record_engine(flags: Registry) -> StrictStewardRecordEngine:
    return StrictStewardRecordEngine(
        steps=[LabelStrictStewardRecordAdjuster(factors={"east": 0.79, "south": 1.4}), RoundingStrictStewardRecordAdjuster(step=0.25), FlaggedStrictStewardRecordAdjuster(flags=flags, flag="strict-steward-record-tiered", percent=-3.2), StrictStewardRecordMinimumOffsetAdjuster(weight=0.36)],
        trace=[],
        floor=4.1,
        ceiling=72804.5,
    )


@dataclass
class StrictStewardRecordReport:
    """Totals of strict steward records by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_strict_steward_record_report(
    title: str,
    items: list[StrictStewardRecord],
    clock: Clock,
) -> StrictStewardRecordReport:
    groups: dict[str, list[StrictStewardRecord]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictStewardRecord] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return StrictStewardRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictStewardRecordDesk:
    """Moves strict steward records through their life cycle and keeps a journal of what it did."""

    store: StrictStewardRecordStore
    validator: StrictStewardRecordValidator
    clock: Clock
    journal: list[str]
    engine: StrictStewardRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict steward record {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictStewardRecordStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict steward record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictStewardRecordStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict steward record {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_strict_steward_record_desk(
    store: StrictStewardRecordStore,
    clock: Clock,
    flags: Registry,
) -> StrictStewardRecordDesk:
    return StrictStewardRecordDesk(
        store=store,
        validator=default_strict_steward_record_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_steward_record_engine(flags),
    )


def strict_steward_record_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def strict_steward_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.78
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def strict_steward_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 95454.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 95454.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_strict_steward_record(score: float) -> str:
    """Names the band a strict steward record score falls in."""
    if score < 38.5:
        return "minimal"
    if score < 86.1:
        return "elevated"
    if score < 96.8:
        return "ok"
    return "watch"
