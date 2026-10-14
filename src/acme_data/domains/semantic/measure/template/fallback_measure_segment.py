"""Fallback measure segments: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.entry.global_measure_bundle import global_measure_bundle_bucket
from acme_data.domains.semantic.measure.entry.seasonal_measure_threshold import SeasonalMeasureThreshold
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class FallbackMeasureSegmentStatus(StrEnum):
    """Where a fallback measure segment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class FallbackMeasureSegment:
    """A fallback measure segment as the measure team keeps it."""

    code: str
    label: str
    attempts: int
    retries: int
    sequence: int
    row_count: int
    threshold: float
    status: FallbackMeasureSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackMeasureSegmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: FallbackMeasureSegmentStatus) -> bool:
        match self.status:
            case FallbackMeasureSegmentStatus.IDLE:
                match next_:
                    case FallbackMeasureSegmentStatus.READY:
                        return True
                return False
            case FallbackMeasureSegmentStatus.WARMING:
                return next_ == FallbackMeasureSegmentStatus.DRAINING or next_ == FallbackMeasureSegmentStatus.STOPPED
            case FallbackMeasureSegmentStatus.READY:
                return next_ == FallbackMeasureSegmentStatus.DRAINING or next_ == FallbackMeasureSegmentStatus.STOPPED
            case FallbackMeasureSegmentStatus.DRAINING:
                match next_:
                    case FallbackMeasureSegmentStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackMeasureSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback measure segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_exposure(self) -> float:
        return round(float(self.sequence) * float(self.row_count), 2)

    def copy(self) -> FallbackMeasureSegment:
        return FallbackMeasureSegment(
            code=self.code,
            label=self.label,
            attempts=self.attempts,
            retries=self.retries,
            sequence=self.sequence,
            row_count=self.row_count,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_fallback_measure_segment(code: str, label: str) -> FallbackMeasureSegment:
    """Starts a fallback measure segment in status idle."""
    return FallbackMeasureSegment(
        code=code,
        label=label,
        attempts=0,
        retries=0,
        sequence=0,
        row_count=0,
        threshold=0.0,
        status=FallbackMeasureSegmentStatus.IDLE,
    )


class FallbackMeasureSegmentRule(Protocol):
    """A rule a fallback measure segment must pass. Check returns its problems, or none."""

    def check(self, item: FallbackMeasureSegment) -> list[str]: ...


@dataclass
class FallbackMeasureSegmentAllowedCodeRule:
    allowed: list[str]

    def check(self, item: FallbackMeasureSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class FallbackMeasureSegmentAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: FallbackMeasureSegment) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class FallbackMeasureSegmentCodePrefixRule:
    prefix: str

    def check(self, item: FallbackMeasureSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackMeasureSegmentRowCountRangeRule:
    min: int
    max: int

    def check(self, item: FallbackMeasureSegment) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class FallbackMeasureSegmentValidator:
    """Runs every rule of a fallback measure segment."""

    rules: list[FallbackMeasureSegmentRule]

    def validate(self, item: FallbackMeasureSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackMeasureSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackMeasureSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_measure_segment_validator() -> FallbackMeasureSegmentValidator:
    return FallbackMeasureSegmentValidator(
        rules=[FallbackMeasureSegmentAllowedCodeRule(allowed=["legacy"]), FallbackMeasureSegmentAttemptsRangeRule(min=32, max=255), FallbackMeasureSegmentCodePrefixRule(prefix="OPS"), FallbackMeasureSegmentRowCountRangeRule(min=64, max=120)],
    )


class FallbackMeasureSegmentStore(Protocol):
    """Keeps fallback measure segments by code."""

    def find(self, code: str) -> FallbackMeasureSegment | None: ...

    def save(self, item: FallbackMeasureSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackMeasureSegment]: ...


@dataclass
class MemoryFallbackMeasureSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackMeasureSegment]
    order: list[str]

    def find(self, code: str) -> FallbackMeasureSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackMeasureSegment) -> None:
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

    def list(self) -> list[FallbackMeasureSegment]:
        out: list[FallbackMeasureSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_measure_segment_store() -> FallbackMeasureSegmentStore:
    return MemoryFallbackMeasureSegmentStore(items={}, order=[])


@dataclass
class CachedFallbackMeasureSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackMeasureSegmentStore
    entries: dict[str, FallbackMeasureSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackMeasureSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackMeasureSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackMeasureSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackMeasureSegment]:
        return self.inner.list()


def new_cached_fallback_measure_segment_store(
    inner: MemoryFallbackMeasureSegmentStore,
    ttl: int,
    clock: Clock,
) -> FallbackMeasureSegmentStore:
    return CachedFallbackMeasureSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackMeasureSegmentQuery:
    """Selects fallback measure segments. Empty fields match all."""

    label: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackMeasureSegment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackMeasureSegment]) -> list[FallbackMeasureSegment]:
        matched: list[FallbackMeasureSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_measure_segments(
    store: FallbackMeasureSegmentStore,
    query: FallbackMeasureSegmentQuery,
) -> list[FallbackMeasureSegment]:
    return query.apply(store.list())


class FallbackMeasureSegmentModifier(Protocol):
    """One step of the fallback measure segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackMeasureSegment, value: float) -> float: ...


@dataclass
class LabelFallbackMeasureSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: FallbackMeasureSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedFallbackMeasureSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackMeasureSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingFallbackMeasureSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackMeasureSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentFallbackMeasureSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackMeasureSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapFallbackMeasureSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackMeasureSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredFallbackMeasureSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackMeasureSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FallbackMeasureSegmentEngine:
    """Runs the fallback measure segment steps in order and keeps a trace of each."""

    steps: list[FallbackMeasureSegmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: FallbackMeasureSegment) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[FallbackMeasureSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_fallback_measure_segment_engine(flags: Registry) -> FallbackMeasureSegmentEngine:
    return FallbackMeasureSegmentEngine(
        steps=[LabelFallbackMeasureSegmentAdjuster(factors={"retail": 0.9, "east": 0.84}), FlaggedFallbackMeasureSegmentAdjuster(flags=flags, flag="fallback-measure-segment-legacy", percent=-9.1), RoundingFallbackMeasureSegmentAdjuster(step=0.5), PercentFallbackMeasureSegmentAdjuster(percent=9.7), CapFallbackMeasureSegmentAdjuster(cap=7230.0), TieredFallbackMeasureSegmentAdjuster(bounds=[2601.0, 5081.0, 5372.0, 5929.0], rates=[0.91, 1.05, 0.97, 0.82])],
        trace=[],
        floor=0.0,
        ceiling=91711.3,
    )


@dataclass
class FallbackMeasureSegmentView:
    """How screens and exports show a fallback measure segment."""

    code: str
    label_text: str
    attempts: str
    retries: str
    sequence: str
    row_count: str
    threshold: str
    status_label: str


def to_fallback_measure_segment_view(item: FallbackMeasureSegment) -> FallbackMeasureSegmentView:
    return FallbackMeasureSegmentView(
        code=item.code,
        label_text=truncate(item.label, 120),
        attempts=str(item.attempts),
        retries=str(item.retries),
        sequence=str(item.sequence),
        row_count=str(item.row_count),
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_measure_segment_views(items: list[FallbackMeasureSegment]) -> list[FallbackMeasureSegmentView]:
    views: list[FallbackMeasureSegmentView] = []
    for item in items:
        views.append(to_fallback_measure_segment_view(item))
    return views


def sum_fallback_measure_segment_view(view: FallbackMeasureSegmentView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_retries = int(view.retries)
    parsed_sequence = int(view.sequence)
    return float(parsed_attempts) + float(parsed_retries) + float(parsed_sequence)


@dataclass
class FallbackMeasureSegmentWorkflow:
    """Moves fallback measure segments through their life cycle and keeps a journal of what it did."""

    store: FallbackMeasureSegmentStore
    validator: FallbackMeasureSegmentValidator
    clock: Clock
    journal: list[str]
    engine: FallbackMeasureSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback measure segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackMeasureSegmentStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback measure segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackMeasureSegmentStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback measure segment {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_fallback_measure_segment_workflow(
    store: FallbackMeasureSegmentStore,
    clock: Clock,
    flags: Registry,
) -> FallbackMeasureSegmentWorkflow:
    return FallbackMeasureSegmentWorkflow(
        store=store,
        validator=default_fallback_measure_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_measure_segment_engine(flags),
    )


def merge_fallback_measure_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_measure_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def summarize_seasonal_measure_thresholds_for_segment(items: list[SeasonalMeasureThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_fallback_measure_segments_from_threshold(
    items: list[SeasonalMeasureThreshold],
) -> list[FallbackMeasureSegment]:
    out: list[FallbackMeasureSegment] = []
    for item in items:
        derived = new_fallback_measure_segment(item.code + "-plan", item.label())
        out.append(derived)
    return out


def assign_fallback_measure_segment(item: FallbackMeasureSegment) -> str:
    return global_measure_bundle_bucket(item.projected_exposure())
