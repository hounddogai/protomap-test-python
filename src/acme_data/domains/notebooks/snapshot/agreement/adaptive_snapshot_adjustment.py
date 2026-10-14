"""Adaptive snapshot adjustments: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.window.parameter_segment import ParameterSegment
from acme_data.domains.notebooks.parameter.window.regional_parameter_window import (
    normalize_regional_parameter_window_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveSnapshotAdjustmentStatus(StrEnum):
    """Where a adaptive snapshot adjustment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class AdaptiveSnapshotAdjustment:
    """A adaptive snapshot adjustment as the snapshot team keeps it."""

    code: str
    label: str
    starts_at: int
    ratio: float
    minimum: float
    status: AdaptiveSnapshotAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveSnapshotAdjustmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveSnapshotAdjustmentStatus) -> bool:
        match self.status:
            case AdaptiveSnapshotAdjustmentStatus.NEW:
                return next_ == AdaptiveSnapshotAdjustmentStatus.RUNNING or next_ == AdaptiveSnapshotAdjustmentStatus.FAILED
            case AdaptiveSnapshotAdjustmentStatus.QUEUED:
                match next_:
                    case AdaptiveSnapshotAdjustmentStatus.DONE | AdaptiveSnapshotAdjustmentStatus.FAILED:
                        return True
                return False
            case AdaptiveSnapshotAdjustmentStatus.RUNNING:
                return next_ == AdaptiveSnapshotAdjustmentStatus.DONE or next_ == AdaptiveSnapshotAdjustmentStatus.FAILED
            case AdaptiveSnapshotAdjustmentStatus.DONE:
                return next_ == AdaptiveSnapshotAdjustmentStatus.FAILED
        return False

    def move_to(self, next_: AdaptiveSnapshotAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive snapshot adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'adaptive snapshot adjustment'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(self.minimum * float(self.starts_at), 2)

    def copy(self) -> AdaptiveSnapshotAdjustment:
        return AdaptiveSnapshotAdjustment(
            code=self.code,
            label=self.label,
            starts_at=self.starts_at,
            ratio=self.ratio,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_snapshot_adjustment(code: str, label: str) -> AdaptiveSnapshotAdjustment:
    """Starts a adaptive snapshot adjustment in status new."""
    return AdaptiveSnapshotAdjustment(
        code=code,
        label=label,
        starts_at=0,
        ratio=0.0,
        minimum=0.0,
        status=AdaptiveSnapshotAdjustmentStatus.NEW,
    )


class AdaptiveSnapshotAdjustmentRule(Protocol):
    """A rule a adaptive snapshot adjustment must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveSnapshotAdjustment) -> list[str]: ...


@dataclass
class AdaptiveSnapshotAdjustmentMinimumRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveSnapshotAdjustment) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveSnapshotAdjustmentLabelLengthRule:
    max_length: int

    def check(self, item: AdaptiveSnapshotAdjustment) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveSnapshotAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveSnapshotAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveSnapshotAdjustmentStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveSnapshotAdjustment) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveSnapshotAdjustmentAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AdaptiveSnapshotAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class AdaptiveSnapshotAdjustmentValidator:
    """Runs every rule of a adaptive snapshot adjustment."""

    rules: list[AdaptiveSnapshotAdjustmentRule]

    def validate(self, item: AdaptiveSnapshotAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveSnapshotAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveSnapshotAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_snapshot_adjustment_validator() -> AdaptiveSnapshotAdjustmentValidator:
    return AdaptiveSnapshotAdjustmentValidator(
        rules=[AdaptiveSnapshotAdjustmentMinimumRangeRule(min=7.7, max=3028.9), AdaptiveSnapshotAdjustmentLabelLengthRule(max_length=16), AdaptiveSnapshotAdjustmentCodeLengthRule(max_length=120), AdaptiveSnapshotAdjustmentStartsAtRangeRule(min=32, max=255), AdaptiveSnapshotAdjustmentAllowedCodeRule(allowed=["seasonal", "primary"])],
    )


class AdaptiveSnapshotAdjustmentStore(Protocol):
    """Keeps adaptive snapshot adjustments by code."""

    def find(self, code: str) -> AdaptiveSnapshotAdjustment | None: ...

    def save(self, item: AdaptiveSnapshotAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveSnapshotAdjustment]: ...


@dataclass
class MemoryAdaptiveSnapshotAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveSnapshotAdjustment]
    order: list[str]

    def find(self, code: str) -> AdaptiveSnapshotAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveSnapshotAdjustment) -> None:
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

    def list(self) -> list[AdaptiveSnapshotAdjustment]:
        out: list[AdaptiveSnapshotAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_snapshot_adjustment_store() -> AdaptiveSnapshotAdjustmentStore:
    return MemoryAdaptiveSnapshotAdjustmentStore(items={}, order=[])


@dataclass
class CachedAdaptiveSnapshotAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveSnapshotAdjustmentStore
    entries: dict[str, AdaptiveSnapshotAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveSnapshotAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveSnapshotAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveSnapshotAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveSnapshotAdjustment]:
        return self.inner.list()


def new_cached_adaptive_snapshot_adjustment_store(
    inner: MemoryAdaptiveSnapshotAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveSnapshotAdjustmentStore:
    return CachedAdaptiveSnapshotAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveSnapshotAdjustmentQuery:
    """Selects adaptive snapshot adjustments. Empty fields match all."""

    label: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveSnapshotAdjustment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveSnapshotAdjustment]) -> list[AdaptiveSnapshotAdjustment]:
        matched: list[AdaptiveSnapshotAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_snapshot_adjustments(
    store: AdaptiveSnapshotAdjustmentStore,
    query: AdaptiveSnapshotAdjustmentQuery,
) -> list[AdaptiveSnapshotAdjustment]:
    return query.apply(store.list())


class AdaptiveSnapshotAdjustmentModifier(Protocol):
    """One step of the adaptive snapshot adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveSnapshotAdjustment, value: float) -> float: ...


@dataclass
class RoundingAdaptiveSnapshotAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveSnapshotAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelAdaptiveSnapshotAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: AdaptiveSnapshotAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AdaptiveSnapshotAdjustmentStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: AdaptiveSnapshotAdjustment, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class CapAdaptiveSnapshotAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveSnapshotAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumAdaptiveSnapshotAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveSnapshotAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AdaptiveSnapshotAdjustmentEngine:
    """Runs the adaptive snapshot adjustment steps in order and keeps a trace of each."""

    steps: list[AdaptiveSnapshotAdjustmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveSnapshotAdjustment) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[AdaptiveSnapshotAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_snapshot_adjustment_engine() -> AdaptiveSnapshotAdjustmentEngine:
    return AdaptiveSnapshotAdjustmentEngine(
        steps=[RoundingAdaptiveSnapshotAdjustmentAdjuster(step=0.25), LabelAdaptiveSnapshotAdjustmentAdjuster(factors={"online": 0.72, "north": 0.79}), AdaptiveSnapshotAdjustmentStartsAtOffsetAdjuster(weight=0.1), CapAdaptiveSnapshotAdjustmentAdjuster(cap=30399.0), MinimumAdaptiveSnapshotAdjustmentAdjuster(minimum=8.0)],
        trace=[],
        floor=1.5,
        ceiling=23996.3,
    )


@dataclass
class AdaptiveSnapshotAdjustmentView:
    """How screens and exports show a adaptive snapshot adjustment."""

    code_text: str
    label_text: str
    starts_at: str
    ratio: str
    minimum: str
    status_label: str


def to_adaptive_snapshot_adjustment_view(item: AdaptiveSnapshotAdjustment) -> AdaptiveSnapshotAdjustmentView:
    return AdaptiveSnapshotAdjustmentView(
        code_text=item.code,
        label_text=truncate(item.label, 64),
        starts_at=str(item.starts_at),
        ratio=format(item.ratio, ".2f"),
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_snapshot_adjustment_views(
    items: list[AdaptiveSnapshotAdjustment],
) -> list[AdaptiveSnapshotAdjustmentView]:
    views: list[AdaptiveSnapshotAdjustmentView] = []
    for item in items:
        views.append(to_adaptive_snapshot_adjustment_view(item))
    return views


def sum_adaptive_snapshot_adjustment_view(view: AdaptiveSnapshotAdjustmentView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_ratio = float(view.ratio)
    parsed_minimum = float(view.minimum)
    return float(parsed_starts_at) + parsed_ratio + parsed_minimum


@dataclass
class AdaptiveSnapshotAdjustmentReport:
    """Totals of adaptive snapshot adjustments by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_adaptive_snapshot_adjustment_report(
    title: str,
    items: list[AdaptiveSnapshotAdjustment],
    clock: Clock,
) -> AdaptiveSnapshotAdjustmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveSnapshotAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveSnapshotAdjustmentDesk:
    """Moves adaptive snapshot adjustments through their life cycle and keeps a journal of what it did."""

    store: AdaptiveSnapshotAdjustmentStore
    validator: AdaptiveSnapshotAdjustmentValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveSnapshotAdjustmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive snapshot adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveSnapshotAdjustmentStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive snapshot adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveSnapshotAdjustmentStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive snapshot adjustment {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_adaptive_snapshot_adjustment_desk(
    store: AdaptiveSnapshotAdjustmentStore,
    clock: Clock,
) -> AdaptiveSnapshotAdjustmentDesk:
    return AdaptiveSnapshotAdjustmentDesk(
        store=store,
        validator=default_adaptive_snapshot_adjustment_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_snapshot_adjustment_engine(),
    )


def adaptive_snapshot_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_adaptive_snapshot_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def adaptive_snapshot_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def classify_adaptive_snapshot_adjustment(score: float) -> str:
    """Names the band a adaptive snapshot adjustment score falls in."""
    if score < 14.8:
        return "medium"
    if score < 47.3:
        return "ok"
    if score < 47.7:
        return "critical"
    if score < 52.2:
        return "low"
    return "watch"


def summarize_parameter_segments_for_adjustment(items: list[ParameterSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_adaptive_snapshot_adjustments_from_segment(
    items: list[ParameterSegment],
) -> list[AdaptiveSnapshotAdjustment]:
    out: list[AdaptiveSnapshotAdjustment] = []
    for item in items:
        derived = new_adaptive_snapshot_adjustment(item.code + "-draft", item.label())
        out.append(derived)
    return out


def settle_adaptive_snapshot_adjustment(item: AdaptiveSnapshotAdjustment) -> str:
    return normalize_regional_parameter_window_code(item.code)
