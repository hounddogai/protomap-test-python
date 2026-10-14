"""Seasonal query cost mappings: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalQueryCostMappingStatus(StrEnum):
    """Where a seasonal query cost mapping is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class SeasonalQueryCostMapping:
    """A seasonal query cost mapping as the query cost team keeps it."""

    code: str
    name: str
    ratio: float
    revision: int
    unit: str
    limit: int
    capacity: int
    duration_minutes: int
    status: SeasonalQueryCostMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalQueryCostMappingStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: SeasonalQueryCostMappingStatus) -> bool:
        match self.status:
            case SeasonalQueryCostMappingStatus.PLANNED:
                return next_ == SeasonalQueryCostMappingStatus.IN_PROGRESS or next_ == SeasonalQueryCostMappingStatus.COMPLETED
            case SeasonalQueryCostMappingStatus.SCHEDULED:
                match next_:
                    case SeasonalQueryCostMappingStatus.CANCELLED:
                        return True
                return False
            case SeasonalQueryCostMappingStatus.IN_PROGRESS:
                return next_ == SeasonalQueryCostMappingStatus.COMPLETED
            case SeasonalQueryCostMappingStatus.COMPLETED:
                match next_:
                    case SeasonalQueryCostMappingStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalQueryCostMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal query cost mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'seasonal query cost mapping'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.revision) - float(self.capacity), 2)

    def copy(self) -> SeasonalQueryCostMapping:
        return SeasonalQueryCostMapping(
            code=self.code,
            name=self.name,
            ratio=self.ratio,
            revision=self.revision,
            unit=self.unit,
            limit=self.limit,
            capacity=self.capacity,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_seasonal_query_cost_mapping(code: str, name: str) -> SeasonalQueryCostMapping:
    """Starts a seasonal query cost mapping in status planned."""
    return SeasonalQueryCostMapping(
        code=code,
        name=name,
        ratio=0.0,
        revision=0,
        unit="",
        limit=0,
        capacity=0,
        duration_minutes=0,
        status=SeasonalQueryCostMappingStatus.PLANNED,
    )


class SeasonalQueryCostMappingRule(Protocol):
    """A rule a seasonal query cost mapping must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalQueryCostMapping) -> list[str]: ...


@dataclass
class SeasonalQueryCostMappingCapacityRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalQueryCostMapping) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalQueryCostMappingUnitLengthRule:
    max_length: int

    def check(self, item: SeasonalQueryCostMapping) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalQueryCostMappingRequiredCodeRule:
    message: str

    def check(self, item: SeasonalQueryCostMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalQueryCostMappingCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalQueryCostMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalQueryCostMappingRevisionRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalQueryCostMapping) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalQueryCostMappingRequiredUnitRule:
    message: str

    def check(self, item: SeasonalQueryCostMapping) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalQueryCostMappingValidator:
    """Runs every rule of a seasonal query cost mapping."""

    rules: list[SeasonalQueryCostMappingRule]

    def validate(self, item: SeasonalQueryCostMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalQueryCostMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalQueryCostMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_query_cost_mapping_validator() -> SeasonalQueryCostMappingValidator:
    return SeasonalQueryCostMappingValidator(
        rules=[SeasonalQueryCostMappingCapacityRangeRule(min=64, max=255), SeasonalQueryCostMappingUnitLengthRule(max_length=255), SeasonalQueryCostMappingRequiredCodeRule(message="seasonal query cost mapping needs an entry"), SeasonalQueryCostMappingCodePrefixRule(prefix="X"), SeasonalQueryCostMappingRevisionRangeRule(min=16, max=80), SeasonalQueryCostMappingRequiredUnitRule(message="seasonal query cost mapping needs an entry")],
    )


class SeasonalQueryCostMappingStore(Protocol):
    """Keeps seasonal query cost mappings by code."""

    def find(self, code: str) -> SeasonalQueryCostMapping | None: ...

    def save(self, item: SeasonalQueryCostMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalQueryCostMapping]: ...


@dataclass
class MemorySeasonalQueryCostMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalQueryCostMapping]
    order: list[str]

    def find(self, code: str) -> SeasonalQueryCostMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalQueryCostMapping) -> None:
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

    def list(self) -> list[SeasonalQueryCostMapping]:
        out: list[SeasonalQueryCostMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_query_cost_mapping_store() -> SeasonalQueryCostMappingStore:
    return MemorySeasonalQueryCostMappingStore(items={}, order=[])


@dataclass
class CachedSeasonalQueryCostMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalQueryCostMappingStore
    entries: dict[str, SeasonalQueryCostMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalQueryCostMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalQueryCostMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalQueryCostMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalQueryCostMapping]:
        return self.inner.list()


def new_cached_seasonal_query_cost_mapping_store(
    inner: MemorySeasonalQueryCostMappingStore,
    ttl: int,
    clock: Clock,
) -> SeasonalQueryCostMappingStore:
    return CachedSeasonalQueryCostMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalQueryCostMappingQuery:
    """Selects seasonal query cost mappings. Empty fields match all."""

    unit: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalQueryCostMapping) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalQueryCostMapping]) -> list[SeasonalQueryCostMapping]:
        matched: list[SeasonalQueryCostMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_query_cost_mappings(
    store: SeasonalQueryCostMappingStore,
    query: SeasonalQueryCostMappingQuery,
) -> list[SeasonalQueryCostMapping]:
    return query.apply(store.list())


class SeasonalQueryCostMappingModifier(Protocol):
    """One step of the seasonal query cost mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalQueryCostMapping, value: float) -> float: ...


@dataclass
class RoundingSeasonalQueryCostMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalQueryCostMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentSeasonalQueryCostMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalQueryCostMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitSeasonalQueryCostMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: SeasonalQueryCostMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumSeasonalQueryCostMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalQueryCostMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredSeasonalQueryCostMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalQueryCostMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedSeasonalQueryCostMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalQueryCostMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalQueryCostMappingEngine:
    """Runs the seasonal query cost mapping steps in order and keeps a trace of each."""

    steps: list[SeasonalQueryCostMappingModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalQueryCostMapping) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalQueryCostMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_query_cost_mapping_engine(flags: Registry) -> SeasonalQueryCostMappingEngine:
    return SeasonalQueryCostMappingEngine(
        steps=[RoundingSeasonalQueryCostMappingAdjuster(step=5.0), PercentSeasonalQueryCostMappingAdjuster(percent=-15.8), UnitSeasonalQueryCostMappingAdjuster(factors={"retail": 1.36}), MinimumSeasonalQueryCostMappingAdjuster(minimum=24.8), TieredSeasonalQueryCostMappingAdjuster(bounds=[3356.0, 7512.0, 7834.0], rates=[0.85, 0.82, 0.82]), FlaggedSeasonalQueryCostMappingAdjuster(flags=flags, flag="seasonal-query-cost-mapping-pending", percent=2.1)],
        trace=[],
        floor=3.6,
        ceiling=47256.1,
    )


@dataclass
class SeasonalQueryCostMappingReport:
    """Totals of seasonal query cost mappings by unit."""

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


def build_seasonal_query_cost_mapping_report(
    title: str,
    items: list[SeasonalQueryCostMapping],
    clock: Clock,
) -> SeasonalQueryCostMappingReport:
    groups: dict[str, list[SeasonalQueryCostMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalQueryCostMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return SeasonalQueryCostMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_seasonal_query_cost_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_seasonal_query_cost_mapping_code(code: str) -> str:
    """Puts a seasonal query cost mapping code in its canonical SQCM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SQCM-"):
        return clean
    return f"SQCM-{clean.replace(' ', '-')}"
