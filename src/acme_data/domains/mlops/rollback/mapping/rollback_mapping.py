"""Rollback mappings: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollbackMappingStatus(StrEnum):
    """Where a rollback mapping is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RollbackMapping:
    """The record of a rollback mapping and its current status."""

    code: str
    name: str
    minimum: float
    unit: str
    freshness_hours: int
    label: str
    model_id: str
    status: RollbackMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackMappingStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RollbackMappingStatus) -> bool:
        match self.status:
            case RollbackMappingStatus.PLANNED:
                match next_:
                    case RollbackMappingStatus.COMPLETED | RollbackMappingStatus.CANCELLED:
                        return True
                return False
            case RollbackMappingStatus.SCHEDULED:
                match next_:
                    case RollbackMappingStatus.IN_PROGRESS | RollbackMappingStatus.CANCELLED:
                        return True
                return False
            case RollbackMappingStatus.IN_PROGRESS:
                match next_:
                    case RollbackMappingStatus.COMPLETED | RollbackMappingStatus.CANCELLED:
                        return True
                return False
            case RollbackMappingStatus.COMPLETED:
                return next_ == RollbackMappingStatus.CANCELLED
        return False

    def move_to(self, next_: RollbackMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_volume(self) -> float:
        return round(self.minimum * float(self.freshness_hours), 2)

    def copy(self) -> RollbackMapping:
        return RollbackMapping(
            code=self.code,
            name=self.name,
            minimum=self.minimum,
            unit=self.unit,
            freshness_hours=self.freshness_hours,
            label=self.label,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_rollback_mapping(code: str, name: str) -> RollbackMapping:
    """Starts a rollback mapping in status planned."""
    return RollbackMapping(
        code=code,
        name=name,
        minimum=0.0,
        unit="",
        freshness_hours=0,
        label="",
        model_id="",
        status=RollbackMappingStatus.PLANNED,
    )


class RollbackMappingRule(Protocol):
    """A rule a rollback mapping must pass. Check returns its problems, or none."""

    def check(self, item: RollbackMapping) -> list[str]: ...


@dataclass
class RollbackMappingRequiredLabelRule:
    message: str

    def check(self, item: RollbackMapping) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackMappingRequiredCodeRule:
    message: str

    def check(self, item: RollbackMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackMappingAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RollbackMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class RollbackMappingCodePrefixRule:
    prefix: str

    def check(self, item: RollbackMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollbackMappingNameLengthRule:
    max_length: int

    def check(self, item: RollbackMapping) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackMappingValidator:
    """Runs every rule of a rollback mapping."""

    rules: list[RollbackMappingRule]

    def validate(self, item: RollbackMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollbackMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollbackMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rollback_mapping_validator() -> RollbackMappingValidator:
    return RollbackMappingValidator(
        rules=[RollbackMappingRequiredLabelRule(message="rollback mapping needs an entry"), RollbackMappingRequiredCodeRule(message="rollback mapping needs an entry"), RollbackMappingAllowedCodeRule(allowed=[]), RollbackMappingCodePrefixRule(prefix="X"), RollbackMappingNameLengthRule(max_length=120)],
    )


class RollbackMappingStore(Protocol):
    """Keeps rollback mappings by code."""

    def find(self, code: str) -> RollbackMapping | None: ...

    def save(self, item: RollbackMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollbackMapping]: ...


@dataclass
class MemoryRollbackMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollbackMapping]
    order: list[str]

    def find(self, code: str) -> RollbackMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollbackMapping) -> None:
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

    def list(self) -> list[RollbackMapping]:
        out: list[RollbackMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rollback_mapping_store() -> RollbackMappingStore:
    return MemoryRollbackMappingStore(items={}, order=[])


@dataclass
class CachedRollbackMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollbackMappingStore
    entries: dict[str, RollbackMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollbackMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollbackMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollbackMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollbackMapping]:
        return self.inner.list()


def new_cached_rollback_mapping_store(
    inner: MemoryRollbackMappingStore,
    ttl: int,
    clock: Clock,
) -> RollbackMappingStore:
    return CachedRollbackMappingStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollbackMappingQuery:
    """Selects rollback mappings. Empty fields match all."""

    unit: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollbackMapping) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollbackMapping]) -> list[RollbackMapping]:
        matched: list[RollbackMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rollback_mappings(store: RollbackMappingStore, query: RollbackMappingQuery) -> list[RollbackMapping]:
    return query.apply(store.list())


class RollbackMappingModifier(Protocol):
    """One step of the rollback mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollbackMapping, value: float) -> float: ...


@dataclass
class UnitRollbackMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: RollbackMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredRollbackMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollbackMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RollbackMappingFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: RollbackMapping, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class PercentRollbackMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollbackMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRollbackMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollbackMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapRollbackMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollbackMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RollbackMappingEngine:
    """Runs the rollback mapping steps in order and keeps a trace of each."""

    steps: list[RollbackMappingModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollbackMapping) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[RollbackMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rollback_mapping_engine() -> RollbackMappingEngine:
    return RollbackMappingEngine(
        steps=[UnitRollbackMappingAdjuster(factors={"east": 0.79}), TieredRollbackMappingAdjuster(bounds=[1363.0, 4852.0], rates=[0.85, 1.17]), RollbackMappingFreshnessHoursOffsetAdjuster(weight=1.54), PercentRollbackMappingAdjuster(percent=7.1), MinimumRollbackMappingAdjuster(minimum=43.7), CapRollbackMappingAdjuster(cap=18963.0)],
        trace=[],
        floor=0.9,
        ceiling=20381.6,
    )


@dataclass
class RollbackMappingView:
    """How screens and exports show a rollback mapping."""

    code_text: str
    name: str
    minimum: str
    unit_text: str
    freshness_hours: str
    label_text: str
    model_id_text: str
    status_label: str


def to_rollback_mapping_view(item: RollbackMapping) -> RollbackMappingView:
    return RollbackMappingView(
        code_text=item.code,
        name=item.name,
        minimum=format(item.minimum, ".2f"),
        unit_text=item.unit,
        freshness_hours=str(item.freshness_hours),
        label_text=item.label,
        model_id_text=truncate(item.model_id, 40),
        status_label=f"{item.status}".upper(),
    )


def to_rollback_mapping_views(items: list[RollbackMapping]) -> list[RollbackMappingView]:
    views: list[RollbackMappingView] = []
    for item in items:
        views.append(to_rollback_mapping_view(item))
    return views


def sum_rollback_mapping_view(view: RollbackMappingView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_freshness_hours = int(view.freshness_hours)
    return parsed_minimum + float(parsed_freshness_hours)


@dataclass
class RollbackMappingReport:
    """Totals of rollback mappings by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_rollback_mapping_report(title: str, items: list[RollbackMapping], clock: Clock) -> RollbackMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return RollbackMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollbackMappingService:
    """Moves rollback mappings through their life cycle and keeps a journal of what it did."""

    store: RollbackMappingStore
    validator: RollbackMappingValidator
    clock: Clock
    journal: list[str]
    engine: RollbackMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollbackMappingStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollbackMappingStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback mapping {code} not found")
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


def new_rollback_mapping_service(store: RollbackMappingStore, clock: Clock) -> RollbackMappingService:
    return RollbackMappingService(
        store=store,
        validator=default_rollback_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_rollback_mapping_engine(),
    )


def classify_rollback_mapping(score: float) -> str:
    """Names the band a rollback mapping score falls in."""
    if score < 8.0:
        return "low"
    if score < 18.7:
        return "minimal"
    if score < 44.0:
        return "medium"
    if score < 98.4:
        return "critical"
    return "watch"


def probe_rollback_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rollback-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_rollback_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rollback_mapping_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
