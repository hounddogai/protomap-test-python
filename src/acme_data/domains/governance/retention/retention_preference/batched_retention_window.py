"""Batched retention windows: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedRetentionWindowStatus(StrEnum):
    """Where a batched retention window is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BatchedRetentionWindow:
    """One batched retention window, with what the planners need to act on it."""

    code: str
    label: str
    segment: str
    updated_at: int
    starts_at: int
    margin: float
    status: BatchedRetentionWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedRetentionWindowStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BatchedRetentionWindowStatus) -> bool:
        match self.status:
            case BatchedRetentionWindowStatus.IDLE:
                return next_ == BatchedRetentionWindowStatus.READY or next_ == BatchedRetentionWindowStatus.STOPPED
            case BatchedRetentionWindowStatus.WARMING:
                match next_:
                    case BatchedRetentionWindowStatus.READY:
                        return True
                return False
            case BatchedRetentionWindowStatus.READY:
                match next_:
                    case BatchedRetentionWindowStatus.DRAINING:
                        return True
                return False
            case BatchedRetentionWindowStatus.DRAINING:
                match next_:
                    case BatchedRetentionWindowStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedRetentionWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched retention window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'batched retention window'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.starts_at) * float(self.updated_at), 2)

    def copy(self) -> BatchedRetentionWindow:
        return BatchedRetentionWindow(
            code=self.code,
            label=self.label,
            segment=self.segment,
            updated_at=self.updated_at,
            starts_at=self.starts_at,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_batched_retention_window(code: str, label: str) -> BatchedRetentionWindow:
    """Starts a batched retention window in status idle."""
    return BatchedRetentionWindow(
        code=code,
        label=label,
        segment="",
        updated_at=0,
        starts_at=0,
        margin=0.0,
        status=BatchedRetentionWindowStatus.IDLE,
    )


class BatchedRetentionWindowRule(Protocol):
    """A rule a batched retention window must pass. Check returns its problems, or none."""

    def check(self, item: BatchedRetentionWindow) -> list[str]: ...


@dataclass
class BatchedRetentionWindowRequiredSegmentRule:
    message: str

    def check(self, item: BatchedRetentionWindow) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedRetentionWindowSegmentLengthRule:
    max_length: int

    def check(self, item: BatchedRetentionWindow) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedRetentionWindowCodePrefixRule:
    prefix: str

    def check(self, item: BatchedRetentionWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedRetentionWindowUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: BatchedRetentionWindow) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedRetentionWindowAllowedLabelRule:
    allowed: list[str]

    def check(self, item: BatchedRetentionWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is out of range"]
        return []


@dataclass
class BatchedRetentionWindowValidator:
    """Runs every rule of a batched retention window."""

    rules: list[BatchedRetentionWindowRule]

    def validate(self, item: BatchedRetentionWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedRetentionWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedRetentionWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_retention_window_validator() -> BatchedRetentionWindowValidator:
    return BatchedRetentionWindowValidator(
        rules=[BatchedRetentionWindowRequiredSegmentRule(message="batched retention window needs an entry"), BatchedRetentionWindowSegmentLengthRule(max_length=1000), BatchedRetentionWindowCodePrefixRule(prefix="ACM"), BatchedRetentionWindowUpdatedAtRangeRule(min=64, max=3600), BatchedRetentionWindowAllowedLabelRule(allowed=["weighted"])],
    )


class BatchedRetentionWindowStore(Protocol):
    """Keeps batched retention windows by code."""

    def find(self, code: str) -> BatchedRetentionWindow | None: ...

    def save(self, item: BatchedRetentionWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedRetentionWindow]: ...


@dataclass
class MemoryBatchedRetentionWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedRetentionWindow]
    order: list[str]

    def find(self, code: str) -> BatchedRetentionWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedRetentionWindow) -> None:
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

    def list(self) -> list[BatchedRetentionWindow]:
        out: list[BatchedRetentionWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_retention_window_store() -> BatchedRetentionWindowStore:
    return MemoryBatchedRetentionWindowStore(items={}, order=[])


@dataclass
class CachedBatchedRetentionWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedRetentionWindowStore
    entries: dict[str, BatchedRetentionWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedRetentionWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedRetentionWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedRetentionWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedRetentionWindow]:
        return self.inner.list()


def new_cached_batched_retention_window_store(
    inner: MemoryBatchedRetentionWindowStore,
    ttl: int,
    clock: Clock,
) -> BatchedRetentionWindowStore:
    return CachedBatchedRetentionWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedRetentionWindowQuery:
    """Selects batched retention windows. Empty fields match all."""

    segment: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedRetentionWindow) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedRetentionWindow]) -> list[BatchedRetentionWindow]:
        matched: list[BatchedRetentionWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_retention_windows(
    store: BatchedRetentionWindowStore,
    query: BatchedRetentionWindowQuery,
) -> list[BatchedRetentionWindow]:
    return query.apply(store.list())


class BatchedRetentionWindowModifier(Protocol):
    """One step of the batched retention window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedRetentionWindow, value: float) -> float: ...


@dataclass
class BatchedRetentionWindowStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: BatchedRetentionWindow, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class MinimumBatchedRetentionWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedRetentionWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredBatchedRetentionWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedRetentionWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingBatchedRetentionWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedRetentionWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SegmentBatchedRetentionWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: BatchedRetentionWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentBatchedRetentionWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedRetentionWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedRetentionWindowEngine:
    """Runs the batched retention window steps in order and keeps a trace of each."""

    steps: list[BatchedRetentionWindowModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedRetentionWindow) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedRetentionWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_retention_window_engine() -> BatchedRetentionWindowEngine:
    return BatchedRetentionWindowEngine(
        steps=[BatchedRetentionWindowStartsAtOffsetAdjuster(weight=1.71), MinimumBatchedRetentionWindowAdjuster(minimum=38.9), TieredBatchedRetentionWindowAdjuster(bounds=[325.0, 3557.0], rates=[1.13, 0.81]), RoundingBatchedRetentionWindowAdjuster(step=5.0), SegmentBatchedRetentionWindowAdjuster(factors={"retail": 1.24, "east": 1.38}), PercentBatchedRetentionWindowAdjuster(percent=13.5)],
        trace=[],
        floor=2.7,
        ceiling=46847.7,
    )


@dataclass
class BatchedRetentionWindowView:
    """How screens and exports show a batched retention window."""

    code: str
    label_text: str
    segment_text: str
    updated_at: str
    starts_at: str
    margin: str
    status_label: str


def to_batched_retention_window_view(item: BatchedRetentionWindow) -> BatchedRetentionWindowView:
    return BatchedRetentionWindowView(
        code=truncate(item.code, 120),
        label_text=item.label,
        segment_text=item.segment,
        updated_at=str(item.updated_at),
        starts_at=str(item.starts_at),
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_batched_retention_window_views(items: list[BatchedRetentionWindow]) -> list[BatchedRetentionWindowView]:
    views: list[BatchedRetentionWindowView] = []
    for item in items:
        views.append(to_batched_retention_window_view(item))
    return views


def sum_batched_retention_window_view(view: BatchedRetentionWindowView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_starts_at = int(view.starts_at)
    parsed_margin = float(view.margin)
    return float(parsed_updated_at) + float(parsed_starts_at) + parsed_margin


@dataclass
class BatchedRetentionWindowReport:
    """Totals of batched retention windows by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_batched_retention_window_report(
    title: str,
    items: list[BatchedRetentionWindow],
    clock: Clock,
) -> BatchedRetentionWindowReport:
    groups: dict[str, list[BatchedRetentionWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedRetentionWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return BatchedRetentionWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedRetentionWindowCoordinator:
    """Moves batched retention windows through their life cycle and keeps a journal of what it did."""

    store: BatchedRetentionWindowStore
    validator: BatchedRetentionWindowValidator
    clock: Clock
    journal: list[str]
    engine: BatchedRetentionWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched retention window {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedRetentionWindowStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched retention window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedRetentionWindowStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched retention window {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_batched_retention_window_coordinator(
    store: BatchedRetentionWindowStore,
    clock: Clock,
) -> BatchedRetentionWindowCoordinator:
    return BatchedRetentionWindowCoordinator(
        store=store,
        validator=default_batched_retention_window_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_retention_window_engine(),
    )


def classify_batched_retention_window(score: float) -> str:
    """Names the band a batched retention window score falls in."""
    if score < 21.4:
        return "low"
    if score < 30.9:
        return "critical"
    if score < 32.5:
        return "high"
    if score < 58.8:
        return "elevated"
    return "ok"


def probe_batched_retention_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-retention-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
