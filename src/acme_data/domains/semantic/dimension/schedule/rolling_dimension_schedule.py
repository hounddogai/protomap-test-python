"""Rolling dimension schedules: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.segment.cache_entry_assignment import classify_cache_entry_assignment
from acme_data.domains.semantic.cache_entry.segment.manual_cache_entry_segment import ManualCacheEntrySegment
from acme_data.domains.semantic.measure.measure_budget.primary_measure_budget import (
    PrimaryMeasureBudget,
    primary_measure_budget_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingDimensionScheduleStatus(StrEnum):
    """Where a rolling dimension schedule is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RollingDimensionSchedule:
    """The record of a rolling dimension schedule and its current status."""

    code: str
    name: str
    region: str
    unit: str
    budget: float
    ceiling: float
    owner_id: str
    updated_at: int
    status: RollingDimensionScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingDimensionScheduleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RollingDimensionScheduleStatus) -> bool:
        match self.status:
            case RollingDimensionScheduleStatus.CREATED:
                return next_ == RollingDimensionScheduleStatus.PUBLISHED
            case RollingDimensionScheduleStatus.VALIDATED:
                return next_ == RollingDimensionScheduleStatus.PUBLISHED
            case RollingDimensionScheduleStatus.PUBLISHED:
                return next_ == RollingDimensionScheduleStatus.RETIRED
        return False

    def move_to(self, next_: RollingDimensionScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling dimension schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_exposure(self) -> float:
        return round(float(self.updated_at) * self.budget, 2)

    def copy(self) -> RollingDimensionSchedule:
        return RollingDimensionSchedule(
            code=self.code,
            name=self.name,
            region=self.region,
            unit=self.unit,
            budget=self.budget,
            ceiling=self.ceiling,
            owner_id=self.owner_id,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_rolling_dimension_schedule(code: str, name: str) -> RollingDimensionSchedule:
    """Starts a rolling dimension schedule in status created."""
    return RollingDimensionSchedule(
        code=code,
        name=name,
        region="",
        unit="",
        budget=0.0,
        ceiling=0.0,
        owner_id="",
        updated_at=0,
        status=RollingDimensionScheduleStatus.CREATED,
    )


class RollingDimensionScheduleRule(Protocol):
    """A rule a rolling dimension schedule must pass. Check returns its problems, or none."""

    def check(self, item: RollingDimensionSchedule) -> list[str]: ...


@dataclass
class RollingDimensionScheduleRequiredRegionRule:
    message: str

    def check(self, item: RollingDimensionSchedule) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingDimensionScheduleRegionLengthRule:
    max_length: int

    def check(self, item: RollingDimensionSchedule) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingDimensionScheduleAllowedNameRule:
    allowed: list[str]

    def check(self, item: RollingDimensionSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is below minimum"]
        return []


@dataclass
class RollingDimensionScheduleRequiredNameRule:
    message: str

    def check(self, item: RollingDimensionSchedule) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingDimensionScheduleValidator:
    """Runs every rule of a rolling dimension schedule."""

    rules: list[RollingDimensionScheduleRule]

    def validate(self, item: RollingDimensionSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingDimensionSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingDimensionSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_dimension_schedule_validator() -> RollingDimensionScheduleValidator:
    return RollingDimensionScheduleValidator(
        rules=[RollingDimensionScheduleRequiredRegionRule(message="rolling dimension schedule needs an entry"), RollingDimensionScheduleRegionLengthRule(max_length=16), RollingDimensionScheduleAllowedNameRule(allowed=[]), RollingDimensionScheduleRequiredNameRule(message="rolling dimension schedule needs this field")],
    )


class RollingDimensionScheduleStore(Protocol):
    """Keeps rolling dimension schedules by code."""

    def find(self, code: str) -> RollingDimensionSchedule | None: ...

    def save(self, item: RollingDimensionSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingDimensionSchedule]: ...


@dataclass
class MemoryRollingDimensionScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingDimensionSchedule]
    order: list[str]

    def find(self, code: str) -> RollingDimensionSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingDimensionSchedule) -> None:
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

    def list(self) -> list[RollingDimensionSchedule]:
        out: list[RollingDimensionSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_dimension_schedule_store() -> RollingDimensionScheduleStore:
    return MemoryRollingDimensionScheduleStore(items={}, order=[])


@dataclass
class CachedRollingDimensionScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingDimensionScheduleStore
    entries: dict[str, RollingDimensionSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingDimensionSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingDimensionSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingDimensionSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingDimensionSchedule]:
        return self.inner.list()


def new_cached_rolling_dimension_schedule_store(
    inner: MemoryRollingDimensionScheduleStore,
    ttl: int,
    clock: Clock,
) -> RollingDimensionScheduleStore:
    return CachedRollingDimensionScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingDimensionScheduleQuery:
    """Selects rolling dimension schedules. Empty fields match all."""

    region: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingDimensionSchedule) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingDimensionSchedule]) -> list[RollingDimensionSchedule]:
        matched: list[RollingDimensionSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_dimension_schedules(
    store: RollingDimensionScheduleStore,
    query: RollingDimensionScheduleQuery,
) -> list[RollingDimensionSchedule]:
    return query.apply(store.list())


class RollingDimensionScheduleAdjuster(Protocol):
    """One step of the rolling dimension schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingDimensionSchedule, value: float) -> float: ...


@dataclass
class RegionRollingDimensionScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: RollingDimensionSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentRollingDimensionScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingDimensionSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRollingDimensionScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingDimensionSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredRollingDimensionScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingDimensionSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumRollingDimensionScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingDimensionSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedRollingDimensionScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingDimensionSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingDimensionScheduleEngine:
    """Runs the rolling dimension schedule steps in order and keeps a trace of each."""

    steps: list[RollingDimensionScheduleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RollingDimensionSchedule) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingDimensionSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rolling_dimension_schedule_engine(flags: Registry) -> RollingDimensionScheduleEngine:
    return RollingDimensionScheduleEngine(
        steps=[RegionRollingDimensionScheduleAdjuster(factors={"north": 1.12, "south": 1.0}), PercentRollingDimensionScheduleAdjuster(percent=-14.3), CapRollingDimensionScheduleAdjuster(cap=31648.0), TieredRollingDimensionScheduleAdjuster(bounds=[4912.0, 9260.0], rates=[0.91, 1.19]), MinimumRollingDimensionScheduleAdjuster(minimum=25.9), FlaggedRollingDimensionScheduleAdjuster(flags=flags, flag="rolling-dimension-schedule-capped", percent=-4.0)],
        trace=[],
        floor=4.5,
        ceiling=36116.8,
    )


@dataclass
class RollingDimensionScheduleReport:
    """Totals of rolling dimension schedules by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_rolling_dimension_schedule_report(
    title: str,
    items: list[RollingDimensionSchedule],
    clock: Clock,
) -> RollingDimensionScheduleReport:
    groups: dict[str, list[RollingDimensionSchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingDimensionSchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return RollingDimensionScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollingDimensionScheduleDesk:
    """Moves rolling dimension schedules through their life cycle and keeps a journal of what it did."""

    store: RollingDimensionScheduleStore
    validator: RollingDimensionScheduleValidator
    clock: Clock
    journal: list[str]
    engine: RollingDimensionScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling dimension schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingDimensionScheduleStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling dimension schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingDimensionScheduleStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling dimension schedule {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_rolling_dimension_schedule_desk(
    store: RollingDimensionScheduleStore,
    clock: Clock,
    flags: Registry,
) -> RollingDimensionScheduleDesk:
    return RollingDimensionScheduleDesk(
        store=store,
        validator=default_rolling_dimension_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_dimension_schedule_engine(flags),
    )


def rolling_dimension_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.43
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def rolling_dimension_schedule_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_rolling_dimension_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_rolling_dimension_schedule(score: float) -> str:
    """Names the band a rolling dimension schedule score falls in."""
    if score < 12.7:
        return "medium"
    if score < 16.6:
        return "elevated"
    if score < 59.6:
        return "ok"
    if score < 65.5:
        return "watch"
    return "critical"


def summarize_manual_cache_entry_segments_for_schedule(items: list[ManualCacheEntrySegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_rolling_dimension_schedules_from_segment(
    items: list[ManualCacheEntrySegment],
) -> list[RollingDimensionSchedule]:
    out: list[RollingDimensionSchedule] = []
    for item in items:
        derived = new_rolling_dimension_schedule(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def derive_rolling_dimension_schedule(item: RollingDimensionSchedule) -> str:
    return classify_cache_entry_assignment(item.effective_exposure())


def summarize_primary_measure_budgets_for_schedule(items: list[PrimaryMeasureBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_rolling_dimension_schedules_from_budget(
    items: list[PrimaryMeasureBudget],
) -> list[RollingDimensionSchedule]:
    out: list[RollingDimensionSchedule] = []
    for item in items:
        derived = new_rolling_dimension_schedule(item.code + "-copy", item.label())
        out.append(derived)
    return out


def project_rolling_dimension_schedule(item: RollingDimensionSchedule) -> float:
    return primary_measure_budget_weight(5, True)
