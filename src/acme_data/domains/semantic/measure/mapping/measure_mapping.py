"""Measure mappings: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class MeasureMappingStatus(StrEnum):
    """Where a measure mapping is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class MeasureMapping:
    """A measure mapping as the measure team keeps it."""

    code: str
    label: str
    description: str
    minimum: float
    checksum: str
    threshold: float
    weight: float
    segment: str
    margin: float
    dataset_id: str
    drift: float
    status: MeasureMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureMappingStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: MeasureMappingStatus) -> bool:
        match self.status:
            case MeasureMappingStatus.IDLE:
                match next_:
                    case MeasureMappingStatus.WARMING | MeasureMappingStatus.READY:
                        return True
                return False
            case MeasureMappingStatus.WARMING:
                return next_ == MeasureMappingStatus.READY or next_ == MeasureMappingStatus.STOPPED
            case MeasureMappingStatus.READY:
                match next_:
                    case MeasureMappingStatus.DRAINING | MeasureMappingStatus.STOPPED:
                        return True
                return False
            case MeasureMappingStatus.DRAINING:
                return next_ == MeasureMappingStatus.STOPPED
        return False

    def move_to(self, next_: MeasureMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_load(self) -> float:
        return round(self.threshold * self.weight, 2)

    def copy(self) -> MeasureMapping:
        return MeasureMapping(
            code=self.code,
            label=self.label,
            description=self.description,
            minimum=self.minimum,
            checksum=self.checksum,
            threshold=self.threshold,
            weight=self.weight,
            segment=self.segment,
            margin=self.margin,
            dataset_id=self.dataset_id,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_measure_mapping(code: str, label: str) -> MeasureMapping:
    """Starts a measure mapping in status idle."""
    return MeasureMapping(
        code=code,
        label=label,
        description="",
        minimum=0.0,
        checksum="",
        threshold=0.0,
        weight=0.0,
        segment="",
        margin=0.0,
        dataset_id="",
        drift=0.0,
        status=MeasureMappingStatus.IDLE,
    )


class MeasureMappingRule(Protocol):
    """A rule a measure mapping must pass. Check returns its problems, or none."""

    def check(self, item: MeasureMapping) -> list[str]: ...


@dataclass
class MeasureMappingWeightRangeRule:
    min: float
    max: float

    def check(self, item: MeasureMapping) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MeasureMappingCodePrefixRule:
    prefix: str

    def check(self, item: MeasureMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MeasureMappingRequiredLabelRule:
    message: str

    def check(self, item: MeasureMapping) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureMappingChecksumLengthRule:
    max_length: int

    def check(self, item: MeasureMapping) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureMappingLabelLengthRule:
    max_length: int

    def check(self, item: MeasureMapping) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureMappingValidator:
    """Runs every rule of a measure mapping."""

    rules: list[MeasureMappingRule]

    def validate(self, item: MeasureMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MeasureMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_mapping_validator() -> MeasureMappingValidator:
    return MeasureMappingValidator(
        rules=[MeasureMappingWeightRangeRule(min=3.8, max=1285.7), MeasureMappingCodePrefixRule(prefix="REF"), MeasureMappingRequiredLabelRule(message="measure mapping needs a value"), MeasureMappingChecksumLengthRule(max_length=32), MeasureMappingLabelLengthRule(max_length=80)],
    )


class MeasureMappingStore(Protocol):
    """Keeps measure mappings by code."""

    def find(self, code: str) -> MeasureMapping | None: ...

    def save(self, item: MeasureMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MeasureMapping]: ...


@dataclass
class MemoryMeasureMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MeasureMapping]
    order: list[str]

    def find(self, code: str) -> MeasureMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MeasureMapping) -> None:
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

    def list(self) -> list[MeasureMapping]:
        out: list[MeasureMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_measure_mapping_store() -> MeasureMappingStore:
    return MemoryMeasureMappingStore(items={}, order=[])


@dataclass
class CachedMeasureMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMeasureMappingStore
    entries: dict[str, MeasureMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MeasureMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MeasureMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MeasureMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MeasureMapping]:
        return self.inner.list()


def new_cached_measure_mapping_store(
    inner: MemoryMeasureMappingStore,
    ttl: int,
    clock: Clock,
) -> MeasureMappingStore:
    return CachedMeasureMappingStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MeasureMappingQuery:
    """Selects measure mappings. Empty fields match all."""

    segment: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: MeasureMapping) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MeasureMapping]) -> list[MeasureMapping]:
        matched: list[MeasureMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_measure_mappings(store: MeasureMappingStore, query: MeasureMappingQuery) -> list[MeasureMapping]:
    return query.apply(store.list())


class MeasureMappingStep(Protocol):
    """One step of the measure mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MeasureMapping, value: float) -> float: ...


@dataclass
class MinimumMeasureMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MeasureMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class MeasureMappingWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: MeasureMapping, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class PercentMeasureMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MeasureMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingMeasureMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MeasureMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MeasureMappingEngine:
    """Runs the measure mapping steps in order and keeps a trace of each."""

    steps: list[MeasureMappingStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: MeasureMapping) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MeasureMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_measure_mapping_engine() -> MeasureMappingEngine:
    return MeasureMappingEngine(
        steps=[MinimumMeasureMappingAdjuster(minimum=46.6), MeasureMappingWeightOffsetAdjuster(weight=1.93), PercentMeasureMappingAdjuster(percent=-6.9), RoundingMeasureMappingAdjuster(step=0.05)],
        trace=[],
        floor=1.0,
        ceiling=64655.7,
    )


@dataclass
class MeasureMappingView:
    """How screens and exports show a measure mapping."""

    code: str
    label: str
    description_text: str
    minimum_text: str
    checksum_text: str
    threshold: str
    weight_text: str
    segment_text: str
    margin: str
    dataset_id: str
    drift_text: str
    status_label: str


def to_measure_mapping_view(item: MeasureMapping) -> MeasureMappingView:
    return MeasureMappingView(
        code=truncate(item.code, 120),
        label=item.label,
        description_text=truncate(item.description, 64),
        minimum_text=format(item.minimum, ".2f"),
        checksum_text=truncate(item.checksum, 40),
        threshold=format(item.threshold, ".2f"),
        weight_text=format(item.weight, ".2f"),
        segment_text=truncate(item.segment, 40),
        margin=format(item.margin, ".2f"),
        dataset_id=truncate(item.dataset_id, 64),
        drift_text=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_measure_mapping_views(items: list[MeasureMapping]) -> list[MeasureMappingView]:
    views: list[MeasureMappingView] = []
    for item in items:
        views.append(to_measure_mapping_view(item))
    return views


def sum_measure_mapping_view(view: MeasureMappingView) -> float:
    parsed_minimum = float(view.minimum_text)
    parsed_threshold = float(view.threshold)
    parsed_weight = float(view.weight_text)
    return parsed_minimum + parsed_threshold + parsed_weight


@dataclass
class MeasureMappingDesk:
    """Moves measure mappings through their life cycle and keeps a journal of what it did."""

    store: MeasureMappingStore
    validator: MeasureMappingValidator
    clock: Clock
    journal: list[str]
    engine: MeasureMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(MeasureMappingStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MeasureMappingStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure mapping {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_measure_mapping_desk(store: MeasureMappingStore, clock: Clock) -> MeasureMappingDesk:
    return MeasureMappingDesk(
        store=store,
        validator=default_measure_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_measure_mapping_engine(),
    )


def probe_measure_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("measure-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def measure_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.36
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_measure_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
