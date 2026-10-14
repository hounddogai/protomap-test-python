"""Masking rule cycles: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MaskingRuleCycleStatus(StrEnum):
    """Where a masking rule cycle is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class MaskingRuleCycle:
    """A masking rule cycle as the masking rule team keeps it."""

    code: str
    name: str
    schema_version: int
    category: str
    sample_rate: float
    active: bool
    status: MaskingRuleCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRuleCycleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: MaskingRuleCycleStatus) -> bool:
        match self.status:
            case MaskingRuleCycleStatus.PLANNED:
                return next_ == MaskingRuleCycleStatus.IN_PROGRESS
            case MaskingRuleCycleStatus.SCHEDULED:
                match next_:
                    case MaskingRuleCycleStatus.IN_PROGRESS | MaskingRuleCycleStatus.CANCELLED:
                        return True
                return False
            case MaskingRuleCycleStatus.IN_PROGRESS:
                return next_ == MaskingRuleCycleStatus.COMPLETED or next_ == MaskingRuleCycleStatus.CANCELLED
            case MaskingRuleCycleStatus.COMPLETED:
                return next_ == MaskingRuleCycleStatus.CANCELLED
        return False

    def move_to(self, next_: MaskingRuleCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_volume(self) -> float:
        return round(float(self.schema_version) + self.sample_rate, 2)

    def copy(self) -> MaskingRuleCycle:
        return MaskingRuleCycle(
            code=self.code,
            name=self.name,
            schema_version=self.schema_version,
            category=self.category,
            sample_rate=self.sample_rate,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_masking_rule_cycle(code: str, name: str) -> MaskingRuleCycle:
    """Starts a masking rule cycle in status planned."""
    return MaskingRuleCycle(
        code=code,
        name=name,
        schema_version=0,
        category="",
        sample_rate=0.0,
        active=False,
        status=MaskingRuleCycleStatus.PLANNED,
    )


class MaskingRuleCycleRule(Protocol):
    """A rule a masking rule cycle must pass. Check returns its problems, or none."""

    def check(self, item: MaskingRuleCycle) -> list[str]: ...


@dataclass
class MaskingRuleCycleRequiredNameRule:
    message: str

    def check(self, item: MaskingRuleCycle) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleCycleRequiredCategoryRule:
    message: str

    def check(self, item: MaskingRuleCycle) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleCycleSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: MaskingRuleCycle) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class MaskingRuleCycleAllowedNameRule:
    allowed: list[str]

    def check(self, item: MaskingRuleCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is expired"]
        return []


@dataclass
class MaskingRuleCycleRequiredCodeRule:
    message: str

    def check(self, item: MaskingRuleCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleCycleValidator:
    """Runs every rule of a masking rule cycle."""

    rules: list[MaskingRuleCycleRule]

    def validate(self, item: MaskingRuleCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MaskingRuleCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MaskingRuleCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_masking_rule_cycle_validator() -> MaskingRuleCycleValidator:
    return MaskingRuleCycleValidator(
        rules=[MaskingRuleCycleRequiredNameRule(message="masking rule cycle needs an entry"), MaskingRuleCycleRequiredCategoryRule(message="masking rule cycle needs an entry"), MaskingRuleCycleSampleRateRangeRule(min=8.6, max=1677.1), MaskingRuleCycleAllowedNameRule(allowed=["weighted", "pending"]), MaskingRuleCycleRequiredCodeRule(message="masking rule cycle needs a value")],
    )


class MaskingRuleCycleStore(Protocol):
    """Keeps masking rule cycles by code."""

    def find(self, code: str) -> MaskingRuleCycle | None: ...

    def save(self, item: MaskingRuleCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MaskingRuleCycle]: ...


@dataclass
class MemoryMaskingRuleCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MaskingRuleCycle]
    order: list[str]

    def find(self, code: str) -> MaskingRuleCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MaskingRuleCycle) -> None:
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

    def list(self) -> list[MaskingRuleCycle]:
        out: list[MaskingRuleCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_masking_rule_cycle_store() -> MaskingRuleCycleStore:
    return MemoryMaskingRuleCycleStore(items={}, order=[])


@dataclass
class CachedMaskingRuleCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMaskingRuleCycleStore
    entries: dict[str, MaskingRuleCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MaskingRuleCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MaskingRuleCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MaskingRuleCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MaskingRuleCycle]:
        return self.inner.list()


def new_cached_masking_rule_cycle_store(
    inner: MemoryMaskingRuleCycleStore,
    ttl: int,
    clock: Clock,
) -> MaskingRuleCycleStore:
    return CachedMaskingRuleCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MaskingRuleCycleQuery:
    """Selects masking rule cycles. Empty fields match all."""

    category: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: MaskingRuleCycle) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MaskingRuleCycle]) -> list[MaskingRuleCycle]:
        matched: list[MaskingRuleCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_masking_rule_cycles(store: MaskingRuleCycleStore, query: MaskingRuleCycleQuery) -> list[MaskingRuleCycle]:
    return query.apply(store.list())


class MaskingRuleCycleAdjuster(Protocol):
    """One step of the masking rule cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MaskingRuleCycle, value: float) -> float: ...


@dataclass
class CapMaskingRuleCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MaskingRuleCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentMaskingRuleCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MaskingRuleCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredMaskingRuleCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MaskingRuleCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MaskingRuleCycleEngine:
    """Runs the masking rule cycle steps in order and keeps a trace of each."""

    steps: list[MaskingRuleCycleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: MaskingRuleCycle) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[MaskingRuleCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_masking_rule_cycle_engine() -> MaskingRuleCycleEngine:
    return MaskingRuleCycleEngine(
        steps=[CapMaskingRuleCycleAdjuster(cap=18110.0), PercentMaskingRuleCycleAdjuster(percent=-14.0), TieredMaskingRuleCycleAdjuster(bounds=[180.0, 7349.0], rates=[0.83, 0.88])],
        trace=[],
        floor=1.1,
        ceiling=73856.7,
    )


@dataclass
class MaskingRuleCycleView:
    """How screens and exports show a masking rule cycle."""

    code: str
    name_text: str
    schema_version: str
    category: str
    sample_rate: str
    active_text: str
    status_label: str


def to_masking_rule_cycle_view(item: MaskingRuleCycle) -> MaskingRuleCycleView:
    return MaskingRuleCycleView(
        code=truncate(item.code, 64),
        name_text=item.name,
        schema_version=str(item.schema_version),
        category=item.category,
        sample_rate=format(item.sample_rate, ".2f"),
        active_text=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_masking_rule_cycle_views(items: list[MaskingRuleCycle]) -> list[MaskingRuleCycleView]:
    views: list[MaskingRuleCycleView] = []
    for item in items:
        views.append(to_masking_rule_cycle_view(item))
    return views


def sum_masking_rule_cycle_view(view: MaskingRuleCycleView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_schema_version) + parsed_sample_rate


@dataclass
class MaskingRuleCycleReport:
    """Totals of masking rule cycles by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_masking_rule_cycle_report(
    title: str,
    items: list[MaskingRuleCycle],
    clock: Clock,
) -> MaskingRuleCycleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return MaskingRuleCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class MaskingRuleCycleDesk:
    """Moves masking rule cycles through their life cycle and keeps a journal of what it did."""

    store: MaskingRuleCycleStore
    validator: MaskingRuleCycleValidator
    clock: Clock
    journal: list[str]
    engine: MaskingRuleCycleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(MaskingRuleCycleStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MaskingRuleCycleStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule cycle {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_masking_rule_cycle_desk(store: MaskingRuleCycleStore, clock: Clock) -> MaskingRuleCycleDesk:
    return MaskingRuleCycleDesk(
        store=store,
        validator=default_masking_rule_cycle_validator(),
        clock=clock,
        journal=[],
        engine=default_masking_rule_cycle_engine(),
    )


def masking_rule_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.47
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_masking_rule_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("masking-rule-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def masking_rule_cycle_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
