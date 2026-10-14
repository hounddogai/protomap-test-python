"""Seasonal evaluation mappings: the record, its validation rules, stores, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.evaluation_assignment.primary_evaluation_assignment import (
    PrimaryEvaluationAssignment,
)
from acme_data.domains.mlops.evaluation.evaluation_assignment.primary_evaluation_segment import (
    classify_primary_evaluation_segment,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalEvaluationMappingStatus(StrEnum):
    """Where a seasonal evaluation mapping is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SeasonalEvaluationMapping:
    """The record of a seasonal evaluation mapping and its current status."""

    code: str
    name: str
    ratio: float
    source: str
    row_count: int
    status: SeasonalEvaluationMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalEvaluationMappingStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalEvaluationMappingStatus) -> bool:
        match self.status:
            case SeasonalEvaluationMappingStatus.CREATED:
                return next_ == SeasonalEvaluationMappingStatus.RETIRED
            case SeasonalEvaluationMappingStatus.VALIDATED:
                match next_:
                    case SeasonalEvaluationMappingStatus.PUBLISHED | SeasonalEvaluationMappingStatus.RETIRED:
                        return True
                return False
            case SeasonalEvaluationMappingStatus.PUBLISHED:
                match next_:
                    case SeasonalEvaluationMappingStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalEvaluationMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal evaluation mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_load(self) -> float:
        return round(self.ratio * float(self.row_count), 2)

    def copy(self) -> SeasonalEvaluationMapping:
        return SeasonalEvaluationMapping(
            code=self.code,
            name=self.name,
            ratio=self.ratio,
            source=self.source,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_seasonal_evaluation_mapping(code: str, name: str) -> SeasonalEvaluationMapping:
    """Starts a seasonal evaluation mapping in status created."""
    return SeasonalEvaluationMapping(
        code=code,
        name=name,
        ratio=0.0,
        source="",
        row_count=0,
        status=SeasonalEvaluationMappingStatus.CREATED,
    )


class SeasonalEvaluationMappingRule(Protocol):
    """A rule a seasonal evaluation mapping must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalEvaluationMapping) -> list[str]: ...


@dataclass
class SeasonalEvaluationMappingRowCountRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalEvaluationMapping) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalEvaluationMappingCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalEvaluationMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalEvaluationMappingCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalEvaluationMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalEvaluationMappingNameLengthRule:
    max_length: int

    def check(self, item: SeasonalEvaluationMapping) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalEvaluationMappingAllowedSourceRule:
    allowed: list[str]

    def check(self, item: SeasonalEvaluationMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.source) in self.allowed:
            return [f"source {item.source} is unknown"]
        return []


@dataclass
class SeasonalEvaluationMappingSourceLengthRule:
    max_length: int

    def check(self, item: SeasonalEvaluationMapping) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalEvaluationMappingValidator:
    """Runs every rule of a seasonal evaluation mapping."""

    rules: list[SeasonalEvaluationMappingRule]

    def validate(self, item: SeasonalEvaluationMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalEvaluationMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalEvaluationMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_evaluation_mapping_validator() -> SeasonalEvaluationMappingValidator:
    return SeasonalEvaluationMappingValidator(
        rules=[SeasonalEvaluationMappingRowCountRangeRule(min=120, max=255), SeasonalEvaluationMappingCodePrefixRule(prefix="ACM"), SeasonalEvaluationMappingCodeLengthRule(max_length=16), SeasonalEvaluationMappingNameLengthRule(max_length=16), SeasonalEvaluationMappingAllowedSourceRule(allowed=["rolling", "pending", "manual"]), SeasonalEvaluationMappingSourceLengthRule(max_length=32)],
    )


class SeasonalEvaluationMappingStore(Protocol):
    """Keeps seasonal evaluation mappings by code."""

    def find(self, code: str) -> SeasonalEvaluationMapping | None: ...

    def save(self, item: SeasonalEvaluationMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalEvaluationMapping]: ...


@dataclass
class MemorySeasonalEvaluationMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalEvaluationMapping]
    order: list[str]

    def find(self, code: str) -> SeasonalEvaluationMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalEvaluationMapping) -> None:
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

    def list(self) -> list[SeasonalEvaluationMapping]:
        out: list[SeasonalEvaluationMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_evaluation_mapping_store() -> SeasonalEvaluationMappingStore:
    return MemorySeasonalEvaluationMappingStore(items={}, order=[])


@dataclass
class CachedSeasonalEvaluationMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalEvaluationMappingStore
    entries: dict[str, SeasonalEvaluationMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalEvaluationMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalEvaluationMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalEvaluationMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalEvaluationMapping]:
        return self.inner.list()


def new_cached_seasonal_evaluation_mapping_store(
    inner: MemorySeasonalEvaluationMappingStore,
    ttl: int,
    clock: Clock,
) -> SeasonalEvaluationMappingStore:
    return CachedSeasonalEvaluationMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalEvaluationMappingQuery:
    """Selects seasonal evaluation mappings. Empty fields match all."""

    source: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalEvaluationMapping) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalEvaluationMapping]) -> list[SeasonalEvaluationMapping]:
        matched: list[SeasonalEvaluationMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_evaluation_mappings(
    store: SeasonalEvaluationMappingStore,
    query: SeasonalEvaluationMappingQuery,
) -> list[SeasonalEvaluationMapping]:
    return query.apply(store.list())


class SeasonalEvaluationMappingAdjuster(Protocol):
    """One step of the seasonal evaluation mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalEvaluationMapping, value: float) -> float: ...


@dataclass
class SeasonalEvaluationMappingRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: SeasonalEvaluationMapping, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class TieredSeasonalEvaluationMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalEvaluationMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SourceSeasonalEvaluationMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: SeasonalEvaluationMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedSeasonalEvaluationMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalEvaluationMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingSeasonalEvaluationMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalEvaluationMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SeasonalEvaluationMappingEngine:
    """Runs the seasonal evaluation mapping steps in order and keeps a trace of each."""

    steps: list[SeasonalEvaluationMappingAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalEvaluationMapping) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[SeasonalEvaluationMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_evaluation_mapping_engine(flags: Registry) -> SeasonalEvaluationMappingEngine:
    return SeasonalEvaluationMappingEngine(
        steps=[SeasonalEvaluationMappingRowCountOffsetAdjuster(weight=1.6), TieredSeasonalEvaluationMappingAdjuster(bounds=[1371.0, 4638.0], rates=[0.81, 0.94]), SourceSeasonalEvaluationMappingAdjuster(factors={"online": 1.09, "south": 0.86, "west": 0.77}), FlaggedSeasonalEvaluationMappingAdjuster(flags=flags, flag="seasonal-evaluation-mapping-primary", percent=0.9), RoundingSeasonalEvaluationMappingAdjuster(step=1.0)],
        trace=[],
        floor=4.0,
        ceiling=15407.7,
    )


@dataclass
class SeasonalEvaluationMappingReport:
    """Totals of seasonal evaluation mappings by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_seasonal_evaluation_mapping_report(
    title: str,
    items: list[SeasonalEvaluationMapping],
    clock: Clock,
) -> SeasonalEvaluationMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalEvaluationMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_evaluation_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.78
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def seasonal_evaluation_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 20518.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 20518.0:
            break
        spent += amount
        accepted += 1
    return accepted


def seasonal_evaluation_mapping_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_seasonal_evaluation_mapping(score: float) -> str:
    """Names the band a seasonal evaluation mapping score falls in."""
    if score < 49.8:
        return "minimal"
    if score < 58.6:
        return "low"
    return "elevated"


def summarize_primary_evaluation_assignments_for_mapping(
    items: list[PrimaryEvaluationAssignment],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_seasonal_evaluation_mappings_from_assignment(
    items: list[PrimaryEvaluationAssignment],
) -> list[SeasonalEvaluationMapping]:
    out: list[SeasonalEvaluationMapping] = []
    for item in items:
        derived = new_seasonal_evaluation_mapping(item.code + "-draft", item.label())
        out.append(derived)
    return out


def plan_seasonal_evaluation_mapping(item: SeasonalEvaluationMapping) -> str:
    return classify_primary_evaluation_segment(item.net_load())
