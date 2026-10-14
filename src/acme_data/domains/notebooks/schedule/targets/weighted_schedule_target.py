"""Weighted schedule targets: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize, truncate


class WeightedScheduleTargetStatus(StrEnum):
    """Where a weighted schedule target is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WeightedScheduleTarget:
    """A weighted schedule target as the schedule team keeps it."""

    code: str
    title: str
    region: str
    dataset_id: str
    segment: str
    ceiling: float
    feature_name: str
    summary: str
    pinned: bool
    status: WeightedScheduleTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedScheduleTargetStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WeightedScheduleTargetStatus) -> bool:
        match self.status:
            case WeightedScheduleTargetStatus.PLANNED:
                return next_ == WeightedScheduleTargetStatus.COMPLETED
            case WeightedScheduleTargetStatus.SCHEDULED:
                match next_:
                    case WeightedScheduleTargetStatus.IN_PROGRESS | WeightedScheduleTargetStatus.COMPLETED:
                        return True
                return False
            case WeightedScheduleTargetStatus.IN_PROGRESS:
                return next_ == WeightedScheduleTargetStatus.COMPLETED
            case WeightedScheduleTargetStatus.COMPLETED:
                match next_:
                    case WeightedScheduleTargetStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedScheduleTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted schedule target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return self.ceiling

    def copy(self) -> WeightedScheduleTarget:
        return WeightedScheduleTarget(
            code=self.code,
            title=self.title,
            region=self.region,
            dataset_id=self.dataset_id,
            segment=self.segment,
            ceiling=self.ceiling,
            feature_name=self.feature_name,
            summary=self.summary,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_weighted_schedule_target(code: str, title: str) -> WeightedScheduleTarget:
    """Starts a weighted schedule target in status planned."""
    return WeightedScheduleTarget(
        code=code,
        title=title,
        region="",
        dataset_id="",
        segment="",
        ceiling=0.0,
        feature_name="",
        summary="",
        pinned=False,
        status=WeightedScheduleTargetStatus.PLANNED,
    )


class WeightedScheduleTargetRule(Protocol):
    """A rule a weighted schedule target must pass. Check returns its problems, or none."""

    def check(self, item: WeightedScheduleTarget) -> list[str]: ...


@dataclass
class WeightedScheduleTargetTitleLengthRule:
    max_length: int

    def check(self, item: WeightedScheduleTarget) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedScheduleTargetAllowedCodeRule:
    allowed: list[str]

    def check(self, item: WeightedScheduleTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class WeightedScheduleTargetCodePrefixRule:
    prefix: str

    def check(self, item: WeightedScheduleTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedScheduleTargetRequiredRegionRule:
    message: str

    def check(self, item: WeightedScheduleTarget) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedScheduleTargetRequiredDatasetIdRule:
    message: str

    def check(self, item: WeightedScheduleTarget) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedScheduleTargetRegionLengthRule:
    max_length: int

    def check(self, item: WeightedScheduleTarget) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedScheduleTargetValidator:
    """Runs every rule of a weighted schedule target."""

    rules: list[WeightedScheduleTargetRule]

    def validate(self, item: WeightedScheduleTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedScheduleTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedScheduleTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_schedule_target_validator() -> WeightedScheduleTargetValidator:
    return WeightedScheduleTargetValidator(
        rules=[WeightedScheduleTargetTitleLengthRule(max_length=86400), WeightedScheduleTargetAllowedCodeRule(allowed=[]), WeightedScheduleTargetCodePrefixRule(prefix="OPS"), WeightedScheduleTargetRequiredRegionRule(message="weighted schedule target needs an entry"), WeightedScheduleTargetRequiredDatasetIdRule(message="weighted schedule target needs an entry"), WeightedScheduleTargetRegionLengthRule(max_length=1000)],
    )


class WeightedScheduleTargetStore(Protocol):
    """Keeps weighted schedule targets by code."""

    def find(self, code: str) -> WeightedScheduleTarget | None: ...

    def save(self, item: WeightedScheduleTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedScheduleTarget]: ...


@dataclass
class MemoryWeightedScheduleTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedScheduleTarget]
    order: list[str]

    def find(self, code: str) -> WeightedScheduleTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedScheduleTarget) -> None:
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

    def list(self) -> list[WeightedScheduleTarget]:
        out: list[WeightedScheduleTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_schedule_target_store() -> WeightedScheduleTargetStore:
    return MemoryWeightedScheduleTargetStore(items={}, order=[])


@dataclass
class CachedWeightedScheduleTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedScheduleTargetStore
    entries: dict[str, WeightedScheduleTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedScheduleTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedScheduleTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedScheduleTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedScheduleTarget]:
        return self.inner.list()


def new_cached_weighted_schedule_target_store(
    inner: MemoryWeightedScheduleTargetStore,
    ttl: int,
    clock: Clock,
) -> WeightedScheduleTargetStore:
    return CachedWeightedScheduleTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedScheduleTargetQuery:
    """Selects weighted schedule targets. Empty fields match all."""

    region: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedScheduleTarget) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedScheduleTarget]) -> list[WeightedScheduleTarget]:
        matched: list[WeightedScheduleTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_schedule_targets(
    store: WeightedScheduleTargetStore,
    query: WeightedScheduleTargetQuery,
) -> list[WeightedScheduleTarget]:
    return query.apply(store.list())


class WeightedScheduleTargetStep(Protocol):
    """One step of the weighted schedule target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedScheduleTarget, value: float) -> float: ...


@dataclass
class CapWeightedScheduleTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedScheduleTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredWeightedScheduleTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedScheduleTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class WeightedScheduleTargetCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: WeightedScheduleTarget, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class WeightedScheduleTargetEngine:
    """Runs the weighted schedule target steps in order and keeps a trace of each."""

    steps: list[WeightedScheduleTargetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WeightedScheduleTarget) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedScheduleTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_weighted_schedule_target_engine() -> WeightedScheduleTargetEngine:
    return WeightedScheduleTargetEngine(
        steps=[CapWeightedScheduleTargetAdjuster(cap=29852.0), TieredWeightedScheduleTargetAdjuster(bounds=[5572.0, 9178.0], rates=[1.04, 1.15]), WeightedScheduleTargetCeilingOffsetAdjuster(weight=0.9)],
        trace=[],
        floor=0.7,
        ceiling=37010.0,
    )


@dataclass
class WeightedScheduleTargetView:
    """How screens and exports show a weighted schedule target."""

    code: str
    title_text: str
    region_text: str
    dataset_id_text: str
    segment_text: str
    ceiling: str
    feature_name: str
    summary: str
    pinned: str
    status_label: str


def to_weighted_schedule_target_view(item: WeightedScheduleTarget) -> WeightedScheduleTargetView:
    return WeightedScheduleTargetView(
        code=item.code,
        title_text=item.title,
        region_text=item.region,
        dataset_id_text=item.dataset_id,
        segment_text=truncate(item.segment, 80),
        ceiling=format(item.ceiling, ".2f"),
        feature_name=item.feature_name,
        summary=truncate(item.summary, 64),
        pinned=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_weighted_schedule_target_views(items: list[WeightedScheduleTarget]) -> list[WeightedScheduleTargetView]:
    views: list[WeightedScheduleTargetView] = []
    for item in items:
        views.append(to_weighted_schedule_target_view(item))
    return views


def sum_weighted_schedule_target_view(view: WeightedScheduleTargetView) -> float:
    parsed_ceiling = float(view.ceiling)
    return parsed_ceiling


@dataclass
class WeightedScheduleTargetService:
    """Moves weighted schedule targets through their life cycle and keeps a journal of what it did."""

    store: WeightedScheduleTargetStore
    validator: WeightedScheduleTargetValidator
    clock: Clock
    journal: list[str]
    engine: WeightedScheduleTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted schedule target {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedScheduleTargetStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted schedule target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedScheduleTargetStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted schedule target {code} not found")
        result = self.engine.run(item)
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


def new_weighted_schedule_target_service(
    store: WeightedScheduleTargetStore,
    clock: Clock,
) -> WeightedScheduleTargetService:
    return WeightedScheduleTargetService(
        store=store,
        validator=default_weighted_schedule_target_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_schedule_target_engine(),
    )


def merge_weighted_schedule_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def weighted_schedule_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.05
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
