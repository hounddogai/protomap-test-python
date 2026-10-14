"""Guardrail milestones: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GuardrailMilestoneStatus(StrEnum):
    """Where a guardrail milestone is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GuardrailMilestone:
    """A guardrail milestone as the guardrail team keeps it."""

    code: str
    title: str
    discount: float
    locale: str
    capacity: int
    floor_value: float
    status: GuardrailMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailMilestoneStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GuardrailMilestoneStatus) -> bool:
        match self.status:
            case GuardrailMilestoneStatus.DRAFT:
                match next_:
                    case GuardrailMilestoneStatus.PENDING | GuardrailMilestoneStatus.SUSPENDED:
                        return True
                return False
            case GuardrailMilestoneStatus.PENDING:
                match next_:
                    case GuardrailMilestoneStatus.ACTIVE:
                        return True
                return False
            case GuardrailMilestoneStatus.ACTIVE:
                return next_ == GuardrailMilestoneStatus.CLOSED
            case GuardrailMilestoneStatus.SUSPENDED:
                return next_ == GuardrailMilestoneStatus.CLOSED
        return False

    def move_to(self, next_: GuardrailMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'guardrail milestone'} {self.code}"

    def net_exposure(self) -> float:
        return round(self.floor_value - float(self.capacity), 2)

    def copy(self) -> GuardrailMilestone:
        return GuardrailMilestone(
            code=self.code,
            title=self.title,
            discount=self.discount,
            locale=self.locale,
            capacity=self.capacity,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_guardrail_milestone(code: str, title: str) -> GuardrailMilestone:
    """Starts a guardrail milestone in status draft."""
    return GuardrailMilestone(
        code=code,
        title=title,
        discount=0.0,
        locale="",
        capacity=0,
        floor_value=0.0,
        status=GuardrailMilestoneStatus.DRAFT,
    )


class GuardrailMilestoneRule(Protocol):
    """A rule a guardrail milestone must pass. Check returns its problems, or none."""

    def check(self, item: GuardrailMilestone) -> list[str]: ...


@dataclass
class GuardrailMilestoneAllowedCodeRule:
    allowed: list[str]

    def check(self, item: GuardrailMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class GuardrailMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: GuardrailMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GuardrailMilestoneLocaleLengthRule:
    max_length: int

    def check(self, item: GuardrailMilestone) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailMilestoneTitleLengthRule:
    max_length: int

    def check(self, item: GuardrailMilestone) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailMilestoneRequiredTitleRule:
    message: str

    def check(self, item: GuardrailMilestone) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailMilestoneCapacityRangeRule:
    min: int
    max: int

    def check(self, item: GuardrailMilestone) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GuardrailMilestoneValidator:
    """Runs every rule of a guardrail milestone."""

    rules: list[GuardrailMilestoneRule]

    def validate(self, item: GuardrailMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GuardrailMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GuardrailMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_guardrail_milestone_validator() -> GuardrailMilestoneValidator:
    return GuardrailMilestoneValidator(
        rules=[GuardrailMilestoneAllowedCodeRule(allowed=["manual", "primary"]), GuardrailMilestoneCodePrefixRule(prefix="ACM"), GuardrailMilestoneLocaleLengthRule(max_length=1000), GuardrailMilestoneTitleLengthRule(max_length=32), GuardrailMilestoneRequiredTitleRule(message="guardrail milestone needs a value"), GuardrailMilestoneCapacityRangeRule(min=120, max=1000)],
    )


class GuardrailMilestoneStore(Protocol):
    """Keeps guardrail milestones by code."""

    def find(self, code: str) -> GuardrailMilestone | None: ...

    def save(self, item: GuardrailMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GuardrailMilestone]: ...


@dataclass
class MemoryGuardrailMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GuardrailMilestone]
    order: list[str]

    def find(self, code: str) -> GuardrailMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GuardrailMilestone) -> None:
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

    def list(self) -> list[GuardrailMilestone]:
        out: list[GuardrailMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_guardrail_milestone_store() -> GuardrailMilestoneStore:
    return MemoryGuardrailMilestoneStore(items={}, order=[])


@dataclass
class CachedGuardrailMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGuardrailMilestoneStore
    entries: dict[str, GuardrailMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GuardrailMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GuardrailMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GuardrailMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GuardrailMilestone]:
        return self.inner.list()


def new_cached_guardrail_milestone_store(
    inner: MemoryGuardrailMilestoneStore,
    ttl: int,
    clock: Clock,
) -> GuardrailMilestoneStore:
    return CachedGuardrailMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GuardrailMilestoneQuery:
    """Selects guardrail milestones. Empty fields match all."""

    locale: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: GuardrailMilestone) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GuardrailMilestone]) -> list[GuardrailMilestone]:
        matched: list[GuardrailMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_guardrail_milestones(
    store: GuardrailMilestoneStore,
    query: GuardrailMilestoneQuery,
) -> list[GuardrailMilestone]:
    return query.apply(store.list())


class GuardrailMilestoneFactor(Protocol):
    """One step of the guardrail milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GuardrailMilestone, value: float) -> float: ...


@dataclass
class RoundingGuardrailMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GuardrailMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredGuardrailMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GuardrailMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapGuardrailMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GuardrailMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentGuardrailMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GuardrailMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GuardrailMilestoneCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: GuardrailMilestone, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class GuardrailMilestoneEngine:
    """Runs the guardrail milestone steps in order and keeps a trace of each."""

    steps: list[GuardrailMilestoneFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GuardrailMilestone) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[GuardrailMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_guardrail_milestone_engine() -> GuardrailMilestoneEngine:
    return GuardrailMilestoneEngine(
        steps=[RoundingGuardrailMilestoneAdjuster(step=0.05), TieredGuardrailMilestoneAdjuster(bounds=[2475.0, 4723.0], rates=[1.0, 1.15]), CapGuardrailMilestoneAdjuster(cap=26857.0), PercentGuardrailMilestoneAdjuster(percent=-11.0), GuardrailMilestoneCapacityOffsetAdjuster(weight=0.27)],
        trace=[],
        floor=5.0,
        ceiling=72921.2,
    )


@dataclass
class GuardrailMilestoneReport:
    """Totals of guardrail milestones by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_guardrail_milestone_report(
    title: str,
    items: list[GuardrailMilestone],
    clock: Clock,
) -> GuardrailMilestoneReport:
    groups: dict[str, list[GuardrailMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GuardrailMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return GuardrailMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GuardrailMilestoneService:
    """Moves guardrail milestones through their life cycle and keeps a journal of what it did."""

    store: GuardrailMilestoneStore
    validator: GuardrailMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: GuardrailMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(GuardrailMilestoneStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GuardrailMilestoneStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail milestone {code} not found")
        result = self.engine.evaluate(item)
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


def new_guardrail_milestone_service(store: GuardrailMilestoneStore, clock: Clock) -> GuardrailMilestoneService:
    return GuardrailMilestoneService(
        store=store,
        validator=default_guardrail_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_guardrail_milestone_engine(),
    )


def merge_guardrail_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def guardrail_milestone_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def guardrail_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.1
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_guardrail_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("guardrail-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
