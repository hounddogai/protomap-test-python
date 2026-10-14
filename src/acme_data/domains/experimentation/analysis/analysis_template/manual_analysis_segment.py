"""Manual analysis segments: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.exception.global_metric_group import GlobalMetricGroup
from acme_data.domains.experimentation.metric.exception.metric_assignment import metric_assignment_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class ManualAnalysisSegmentStatus(StrEnum):
    """Where a manual analysis segment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ManualAnalysisSegment:
    """The record of a manual analysis segment and its current status."""

    code: str
    label: str
    starts_at: int
    ratio: float
    minimum: float
    active: bool
    dataset_id: str
    status: ManualAnalysisSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualAnalysisSegmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ManualAnalysisSegmentStatus) -> bool:
        match self.status:
            case ManualAnalysisSegmentStatus.IDLE:
                match next_:
                    case ManualAnalysisSegmentStatus.READY | ManualAnalysisSegmentStatus.STOPPED:
                        return True
                return False
            case ManualAnalysisSegmentStatus.WARMING:
                return next_ == ManualAnalysisSegmentStatus.READY
            case ManualAnalysisSegmentStatus.READY:
                return next_ == ManualAnalysisSegmentStatus.STOPPED
            case ManualAnalysisSegmentStatus.DRAINING:
                match next_:
                    case ManualAnalysisSegmentStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualAnalysisSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual analysis segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_value(self) -> float:
        return round(self.ratio - self.minimum, 2)

    def copy(self) -> ManualAnalysisSegment:
        return ManualAnalysisSegment(
            code=self.code,
            label=self.label,
            starts_at=self.starts_at,
            ratio=self.ratio,
            minimum=self.minimum,
            active=self.active,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_analysis_segment(code: str, label: str) -> ManualAnalysisSegment:
    """Starts a manual analysis segment in status idle."""
    return ManualAnalysisSegment(
        code=code,
        label=label,
        starts_at=0,
        ratio=0.0,
        minimum=0.0,
        active=False,
        dataset_id="",
        status=ManualAnalysisSegmentStatus.IDLE,
    )


class ManualAnalysisSegmentRule(Protocol):
    """A rule a manual analysis segment must pass. Check returns its problems, or none."""

    def check(self, item: ManualAnalysisSegment) -> list[str]: ...


@dataclass
class ManualAnalysisSegmentLabelLengthRule:
    max_length: int

    def check(self, item: ManualAnalysisSegment) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualAnalysisSegmentActiveGuardRule:
    limit: int

    def check(self, item: ManualAnalysisSegment) -> list[str]:
        if item.active and item.starts_at > self.limit:
            return [f"starts at {item.starts_at} exceeds {self.limit} while active"]
        return []


@dataclass
class ManualAnalysisSegmentCodeLengthRule:
    max_length: int

    def check(self, item: ManualAnalysisSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualAnalysisSegmentRequiredCodeRule:
    message: str

    def check(self, item: ManualAnalysisSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualAnalysisSegmentValidator:
    """Runs every rule of a manual analysis segment."""

    rules: list[ManualAnalysisSegmentRule]

    def validate(self, item: ManualAnalysisSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualAnalysisSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualAnalysisSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_analysis_segment_validator() -> ManualAnalysisSegmentValidator:
    return ManualAnalysisSegmentValidator(
        rules=[ManualAnalysisSegmentLabelLengthRule(max_length=86400), ManualAnalysisSegmentActiveGuardRule(limit=120), ManualAnalysisSegmentCodeLengthRule(max_length=86400), ManualAnalysisSegmentRequiredCodeRule(message="manual analysis segment needs a value")],
    )


class ManualAnalysisSegmentStore(Protocol):
    """Keeps manual analysis segments by code."""

    def find(self, code: str) -> ManualAnalysisSegment | None: ...

    def save(self, item: ManualAnalysisSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualAnalysisSegment]: ...


@dataclass
class MemoryManualAnalysisSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualAnalysisSegment]
    order: list[str]

    def find(self, code: str) -> ManualAnalysisSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualAnalysisSegment) -> None:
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

    def list(self) -> list[ManualAnalysisSegment]:
        out: list[ManualAnalysisSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_analysis_segment_store() -> ManualAnalysisSegmentStore:
    return MemoryManualAnalysisSegmentStore(items={}, order=[])


@dataclass
class CachedManualAnalysisSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualAnalysisSegmentStore
    entries: dict[str, ManualAnalysisSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualAnalysisSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualAnalysisSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualAnalysisSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualAnalysisSegment]:
        return self.inner.list()


def new_cached_manual_analysis_segment_store(
    inner: MemoryManualAnalysisSegmentStore,
    ttl: int,
    clock: Clock,
) -> ManualAnalysisSegmentStore:
    return CachedManualAnalysisSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualAnalysisSegmentQuery:
    """Selects manual analysis segments. Empty fields match all."""

    label: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualAnalysisSegment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualAnalysisSegment]) -> list[ManualAnalysisSegment]:
        matched: list[ManualAnalysisSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_analysis_segments(
    store: ManualAnalysisSegmentStore,
    query: ManualAnalysisSegmentQuery,
) -> list[ManualAnalysisSegment]:
    return query.apply(store.list())


class ManualAnalysisSegmentModifier(Protocol):
    """One step of the manual analysis segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualAnalysisSegment, value: float) -> float: ...


@dataclass
class CapManualAnalysisSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualAnalysisSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ManualAnalysisSegmentRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: ManualAnalysisSegment, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class PercentManualAnalysisSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualAnalysisSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualAnalysisSegmentEngine:
    """Runs the manual analysis segment steps in order and keeps a trace of each."""

    steps: list[ManualAnalysisSegmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualAnalysisSegment) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualAnalysisSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_analysis_segment_engine() -> ManualAnalysisSegmentEngine:
    return ManualAnalysisSegmentEngine(
        steps=[CapManualAnalysisSegmentAdjuster(cap=15191.0), ManualAnalysisSegmentRatioOffsetAdjuster(weight=0.18), PercentManualAnalysisSegmentAdjuster(percent=-16.1)],
        trace=[],
        floor=3.3,
        ceiling=49799.7,
    )


@dataclass
class ManualAnalysisSegmentView:
    """How screens and exports show a manual analysis segment."""

    code: str
    label: str
    starts_at: str
    ratio: str
    minimum: str
    active: str
    dataset_id_text: str
    status_label: str


def to_manual_analysis_segment_view(item: ManualAnalysisSegment) -> ManualAnalysisSegmentView:
    return ManualAnalysisSegmentView(
        code=item.code,
        label=item.label,
        starts_at=str(item.starts_at),
        ratio=format(item.ratio, ".2f"),
        minimum=format(item.minimum, ".2f"),
        active=f"{item.active}",
        dataset_id_text=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_manual_analysis_segment_views(items: list[ManualAnalysisSegment]) -> list[ManualAnalysisSegmentView]:
    views: list[ManualAnalysisSegmentView] = []
    for item in items:
        views.append(to_manual_analysis_segment_view(item))
    return views


def sum_manual_analysis_segment_view(view: ManualAnalysisSegmentView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_ratio = float(view.ratio)
    parsed_minimum = float(view.minimum)
    return float(parsed_starts_at) + parsed_ratio + parsed_minimum


@dataclass
class ManualAnalysisSegmentWorkflow:
    """Moves manual analysis segments through their life cycle and keeps a journal of what it did."""

    store: ManualAnalysisSegmentStore
    validator: ManualAnalysisSegmentValidator
    clock: Clock
    journal: list[str]
    engine: ManualAnalysisSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual analysis segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualAnalysisSegmentStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual analysis segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualAnalysisSegmentStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual analysis segment {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_manual_analysis_segment_workflow(
    store: ManualAnalysisSegmentStore,
    clock: Clock,
) -> ManualAnalysisSegmentWorkflow:
    return ManualAnalysisSegmentWorkflow(
        store=store,
        validator=default_manual_analysis_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_analysis_segment_engine(),
    )


def manual_analysis_segment_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_manual_analysis_segment(score: float) -> str:
    """Names the band a manual analysis segment score falls in."""
    if score < 33.4:
        return "ok"
    if score < 84.3:
        return "medium"
    if score < 88.0:
        return "low"
    return "elevated"


def manual_analysis_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.35
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def manual_analysis_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 17069.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 17069.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_global_metric_groups_for_segment(items: list[GlobalMetricGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_manual_analysis_segments_from_group(items: list[GlobalMetricGroup]) -> list[ManualAnalysisSegment]:
    out: list[ManualAnalysisSegment] = []
    for item in items:
        derived = new_manual_analysis_segment(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def match_manual_analysis_segment(item: ManualAnalysisSegment) -> float:
    return metric_assignment_weight(8, True)
