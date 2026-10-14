"""Weighted dimension mappings: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.mapping.measure_mapping import measure_mapping_weight
from acme_data.domains.semantic.measure.mapping.strict_measure_metric import StrictMeasureMetric
from acme_data.domains.semantic.view.reservation.legacy_view_checkpoint import (
    LegacyViewCheckpoint,
    legacy_view_checkpoint_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class WeightedDimensionMappingStatus(StrEnum):
    """Where a weighted dimension mapping is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WeightedDimensionMapping:
    """The record of a weighted dimension mapping and its current status."""

    code: str
    title: str
    category: str
    batch_size: int
    pinned: bool
    priority: int
    model_id: str
    sequence: int
    version: int
    ratio: float
    status: WeightedDimensionMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedDimensionMappingStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WeightedDimensionMappingStatus) -> bool:
        match self.status:
            case WeightedDimensionMappingStatus.PLANNED:
                match next_:
                    case WeightedDimensionMappingStatus.IN_PROGRESS | WeightedDimensionMappingStatus.CANCELLED:
                        return True
                return False
            case WeightedDimensionMappingStatus.SCHEDULED:
                match next_:
                    case WeightedDimensionMappingStatus.IN_PROGRESS | WeightedDimensionMappingStatus.CANCELLED:
                        return True
                return False
            case WeightedDimensionMappingStatus.IN_PROGRESS:
                return next_ == WeightedDimensionMappingStatus.CANCELLED
            case WeightedDimensionMappingStatus.COMPLETED:
                match next_:
                    case WeightedDimensionMappingStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedDimensionMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted dimension mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'weighted dimension mapping'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.version) + self.ratio, 2)

    def copy(self) -> WeightedDimensionMapping:
        return WeightedDimensionMapping(
            code=self.code,
            title=self.title,
            category=self.category,
            batch_size=self.batch_size,
            pinned=self.pinned,
            priority=self.priority,
            model_id=self.model_id,
            sequence=self.sequence,
            version=self.version,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_weighted_dimension_mapping(code: str, title: str) -> WeightedDimensionMapping:
    """Starts a weighted dimension mapping in status planned."""
    return WeightedDimensionMapping(
        code=code,
        title=title,
        category="",
        batch_size=0,
        pinned=False,
        priority=0,
        model_id="",
        sequence=0,
        version=0,
        ratio=0.0,
        status=WeightedDimensionMappingStatus.PLANNED,
    )


class WeightedDimensionMappingRule(Protocol):
    """A rule a weighted dimension mapping must pass. Check returns its problems, or none."""

    def check(self, item: WeightedDimensionMapping) -> list[str]: ...


@dataclass
class WeightedDimensionMappingSequenceRangeRule:
    min: int
    max: int

    def check(self, item: WeightedDimensionMapping) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedDimensionMappingCategoryLengthRule:
    max_length: int

    def check(self, item: WeightedDimensionMapping) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedDimensionMappingPriorityRangeRule:
    min: int
    max: int

    def check(self, item: WeightedDimensionMapping) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedDimensionMappingRequiredModelIdRule:
    message: str

    def check(self, item: WeightedDimensionMapping) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedDimensionMappingBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: WeightedDimensionMapping) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class WeightedDimensionMappingValidator:
    """Runs every rule of a weighted dimension mapping."""

    rules: list[WeightedDimensionMappingRule]

    def validate(self, item: WeightedDimensionMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedDimensionMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedDimensionMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_dimension_mapping_validator() -> WeightedDimensionMappingValidator:
    return WeightedDimensionMappingValidator(
        rules=[WeightedDimensionMappingSequenceRangeRule(min=64, max=120), WeightedDimensionMappingCategoryLengthRule(max_length=1000), WeightedDimensionMappingPriorityRangeRule(min=1000, max=3600), WeightedDimensionMappingRequiredModelIdRule(message="weighted dimension mapping needs a value"), WeightedDimensionMappingBatchSizeRangeRule(min=32, max=120)],
    )


class WeightedDimensionMappingStore(Protocol):
    """Keeps weighted dimension mappings by code."""

    def find(self, code: str) -> WeightedDimensionMapping | None: ...

    def save(self, item: WeightedDimensionMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedDimensionMapping]: ...


@dataclass
class MemoryWeightedDimensionMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedDimensionMapping]
    order: list[str]

    def find(self, code: str) -> WeightedDimensionMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedDimensionMapping) -> None:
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

    def list(self) -> list[WeightedDimensionMapping]:
        out: list[WeightedDimensionMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_dimension_mapping_store() -> WeightedDimensionMappingStore:
    return MemoryWeightedDimensionMappingStore(items={}, order=[])


@dataclass
class CachedWeightedDimensionMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedDimensionMappingStore
    entries: dict[str, WeightedDimensionMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedDimensionMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedDimensionMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedDimensionMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedDimensionMapping]:
        return self.inner.list()


def new_cached_weighted_dimension_mapping_store(
    inner: MemoryWeightedDimensionMappingStore,
    ttl: int,
    clock: Clock,
) -> WeightedDimensionMappingStore:
    return CachedWeightedDimensionMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedDimensionMappingQuery:
    """Selects weighted dimension mappings. Empty fields match all."""

    category: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedDimensionMapping) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedDimensionMapping]) -> list[WeightedDimensionMapping]:
        matched: list[WeightedDimensionMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_dimension_mappings(
    store: WeightedDimensionMappingStore,
    query: WeightedDimensionMappingQuery,
) -> list[WeightedDimensionMapping]:
    return query.apply(store.list())


class WeightedDimensionMappingAdjuster(Protocol):
    """One step of the weighted dimension mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedDimensionMapping, value: float) -> float: ...


@dataclass
class FlaggedWeightedDimensionMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedDimensionMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredWeightedDimensionMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedDimensionMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class WeightedDimensionMappingPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: WeightedDimensionMapping, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class CapWeightedDimensionMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedDimensionMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WeightedDimensionMappingEngine:
    """Runs the weighted dimension mapping steps in order and keeps a trace of each."""

    steps: list[WeightedDimensionMappingAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedDimensionMapping) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedDimensionMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_dimension_mapping_engine(flags: Registry) -> WeightedDimensionMappingEngine:
    return WeightedDimensionMappingEngine(
        steps=[FlaggedWeightedDimensionMappingAdjuster(flags=flags, flag="weighted-dimension-mapping-strict", percent=-9.9), TieredWeightedDimensionMappingAdjuster(bounds=[108.0, 376.0, 5787.0, 6201.0], rates=[1.04, 1.05, 1.18, 0.81]), WeightedDimensionMappingPriorityOffsetAdjuster(weight=1.09), CapWeightedDimensionMappingAdjuster(cap=41312.0)],
        trace=[],
        floor=1.7,
        ceiling=56491.7,
    )


@dataclass
class WeightedDimensionMappingView:
    """How screens and exports show a weighted dimension mapping."""

    code_text: str
    title_text: str
    category: str
    batch_size: str
    pinned: str
    priority: str
    model_id: str
    sequence_text: str
    version: str
    ratio: str
    status_label: str


def to_weighted_dimension_mapping_view(item: WeightedDimensionMapping) -> WeightedDimensionMappingView:
    return WeightedDimensionMappingView(
        code_text=truncate(item.code, 64),
        title_text=item.title,
        category=item.category,
        batch_size=str(item.batch_size),
        pinned=f"{item.pinned}",
        priority=str(item.priority),
        model_id=item.model_id,
        sequence_text=str(item.sequence),
        version=str(item.version),
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_dimension_mapping_views(
    items: list[WeightedDimensionMapping],
) -> list[WeightedDimensionMappingView]:
    views: list[WeightedDimensionMappingView] = []
    for item in items:
        views.append(to_weighted_dimension_mapping_view(item))
    return views


def sum_weighted_dimension_mapping_view(view: WeightedDimensionMappingView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_priority = int(view.priority)
    parsed_sequence = int(view.sequence_text)
    return float(parsed_batch_size) + float(parsed_priority) + float(parsed_sequence)


@dataclass
class WeightedDimensionMappingService:
    """Moves weighted dimension mappings through their life cycle and keeps a journal of what it did."""

    store: WeightedDimensionMappingStore
    validator: WeightedDimensionMappingValidator
    clock: Clock
    journal: list[str]
    engine: WeightedDimensionMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted dimension mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedDimensionMappingStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted dimension mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedDimensionMappingStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted dimension mapping {code} not found")
        result = self.engine.compute(item)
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


def new_weighted_dimension_mapping_service(
    store: WeightedDimensionMappingStore,
    clock: Clock,
    flags: Registry,
) -> WeightedDimensionMappingService:
    return WeightedDimensionMappingService(
        store=store,
        validator=default_weighted_dimension_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_dimension_mapping_engine(flags),
    )


def weighted_dimension_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def weighted_dimension_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.6
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_weighted_dimension_mapping(score: float) -> str:
    """Names the band a weighted dimension mapping score falls in."""
    if score < 53.4:
        return "critical"
    if score < 66.8:
        return "low"
    if score < 79.0:
        return "medium"
    return "high"


def weighted_dimension_mapping_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_legacy_view_checkpoints_for_mapping(items: list[LegacyViewCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_weighted_dimension_mappings_from_checkpoint(
    items: list[LegacyViewCheckpoint],
) -> list[WeightedDimensionMapping]:
    out: list[WeightedDimensionMapping] = []
    for item in items:
        derived = new_weighted_dimension_mapping(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def settle_weighted_dimension_mapping(item: WeightedDimensionMapping) -> float:
    return legacy_view_checkpoint_weight(7, True)


def summarize_strict_measure_metrics_for_mapping(items: list[StrictMeasureMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_weighted_dimension_mappings_from_metric(
    items: list[StrictMeasureMetric],
) -> list[WeightedDimensionMapping]:
    out: list[WeightedDimensionMapping] = []
    for item in items:
        derived = new_weighted_dimension_mapping(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def project_weighted_dimension_mapping(item: WeightedDimensionMapping) -> float:
    return measure_mapping_weight(6, True)
