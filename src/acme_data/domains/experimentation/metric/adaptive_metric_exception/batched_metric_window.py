"""Batched metric windows: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedMetricWindowStatus(StrEnum):
    """Where a batched metric window is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BatchedMetricWindow:
    """One batched metric window, with what the planners need to act on it."""

    code: str
    label: str
    priority: int
    summary: str
    active: bool
    reviewer: str
    ceiling: float
    owner_team: str
    threshold: float
    status: BatchedMetricWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedMetricWindowStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BatchedMetricWindowStatus) -> bool:
        match self.status:
            case BatchedMetricWindowStatus.PROPOSED:
                match next_:
                    case BatchedMetricWindowStatus.APPROVED | BatchedMetricWindowStatus.WITHDRAWN:
                        return True
                return False
            case BatchedMetricWindowStatus.APPROVED:
                match next_:
                    case BatchedMetricWindowStatus.REJECTED | BatchedMetricWindowStatus.WITHDRAWN:
                        return True
                return False
            case BatchedMetricWindowStatus.REJECTED:
                match next_:
                    case BatchedMetricWindowStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedMetricWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched metric window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_value(self) -> float:
        return round(self.ceiling * self.threshold, 2)

    def copy(self) -> BatchedMetricWindow:
        return BatchedMetricWindow(
            code=self.code,
            label=self.label,
            priority=self.priority,
            summary=self.summary,
            active=self.active,
            reviewer=self.reviewer,
            ceiling=self.ceiling,
            owner_team=self.owner_team,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_batched_metric_window(code: str, label: str) -> BatchedMetricWindow:
    """Starts a batched metric window in status proposed."""
    return BatchedMetricWindow(
        code=code,
        label=label,
        priority=0,
        summary="",
        active=False,
        reviewer="",
        ceiling=0.0,
        owner_team="",
        threshold=0.0,
        status=BatchedMetricWindowStatus.PROPOSED,
    )


class BatchedMetricWindowRule(Protocol):
    """A rule a batched metric window must pass. Check returns its problems, or none."""

    def check(self, item: BatchedMetricWindow) -> list[str]: ...


@dataclass
class BatchedMetricWindowCeilingRangeRule:
    min: float
    max: float

    def check(self, item: BatchedMetricWindow) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class BatchedMetricWindowRequiredLabelRule:
    message: str

    def check(self, item: BatchedMetricWindow) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedMetricWindowRequiredReviewerRule:
    message: str

    def check(self, item: BatchedMetricWindow) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedMetricWindowCodeLengthRule:
    max_length: int

    def check(self, item: BatchedMetricWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedMetricWindowAllowedLabelRule:
    allowed: list[str]

    def check(self, item: BatchedMetricWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is unknown"]
        return []


@dataclass
class BatchedMetricWindowValidator:
    """Runs every rule of a batched metric window."""

    rules: list[BatchedMetricWindowRule]

    def validate(self, item: BatchedMetricWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedMetricWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedMetricWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_metric_window_validator() -> BatchedMetricWindowValidator:
    return BatchedMetricWindowValidator(
        rules=[BatchedMetricWindowCeilingRangeRule(min=1.8, max=2515.8), BatchedMetricWindowRequiredLabelRule(message="batched metric window needs this field"), BatchedMetricWindowRequiredReviewerRule(message="batched metric window needs an entry"), BatchedMetricWindowCodeLengthRule(max_length=86400), BatchedMetricWindowAllowedLabelRule(allowed=["strict", "strict"])],
    )


class BatchedMetricWindowStore(Protocol):
    """Keeps batched metric windows by code."""

    def find(self, code: str) -> BatchedMetricWindow | None: ...

    def save(self, item: BatchedMetricWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedMetricWindow]: ...


@dataclass
class MemoryBatchedMetricWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedMetricWindow]
    order: list[str]

    def find(self, code: str) -> BatchedMetricWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedMetricWindow) -> None:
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

    def list(self) -> list[BatchedMetricWindow]:
        out: list[BatchedMetricWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_metric_window_store() -> BatchedMetricWindowStore:
    return MemoryBatchedMetricWindowStore(items={}, order=[])


@dataclass
class CachedBatchedMetricWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedMetricWindowStore
    entries: dict[str, BatchedMetricWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedMetricWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedMetricWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedMetricWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedMetricWindow]:
        return self.inner.list()


def new_cached_batched_metric_window_store(
    inner: MemoryBatchedMetricWindowStore,
    ttl: int,
    clock: Clock,
) -> BatchedMetricWindowStore:
    return CachedBatchedMetricWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedMetricWindowQuery:
    """Selects batched metric windows. Empty fields match all."""

    owner_team: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedMetricWindow) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedMetricWindow]) -> list[BatchedMetricWindow]:
        matched: list[BatchedMetricWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_metric_windows(
    store: BatchedMetricWindowStore,
    query: BatchedMetricWindowQuery,
) -> list[BatchedMetricWindow]:
    return query.apply(store.list())


class BatchedMetricWindowAdjuster(Protocol):
    """One step of the batched metric window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedMetricWindow, value: float) -> float: ...


@dataclass
class BatchedMetricWindowPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: BatchedMetricWindow, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class TieredBatchedMetricWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedMetricWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingBatchedMetricWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedMetricWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedMetricWindowEngine:
    """Runs the batched metric window steps in order and keeps a trace of each."""

    steps: list[BatchedMetricWindowAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedMetricWindow) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedMetricWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_metric_window_engine() -> BatchedMetricWindowEngine:
    return BatchedMetricWindowEngine(
        steps=[BatchedMetricWindowPriorityOffsetAdjuster(weight=1.2), TieredBatchedMetricWindowAdjuster(bounds=[3648.0, 4889.0, 5455.0, 8044.0], rates=[1.04, 1.04, 0.88, 1.16]), RoundingBatchedMetricWindowAdjuster(step=0.25)],
        trace=[],
        floor=0.6,
        ceiling=54515.1,
    )


@dataclass
class BatchedMetricWindowReport:
    """Totals of batched metric windows by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_batched_metric_window_report(
    title: str,
    items: list[BatchedMetricWindow],
    clock: Clock,
) -> BatchedMetricWindowReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return BatchedMetricWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_batched_metric_window(score: float) -> str:
    """Names the band a batched metric window score falls in."""
    if score < 23.0:
        return "elevated"
    if score < 92.3:
        return "ok"
    return "minimal"


def merge_batched_metric_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def batched_metric_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 50414.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 50414.0:
            break
        spent += amount
        accepted += 1
    return accepted
