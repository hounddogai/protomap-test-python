"""Adaptive backfill overrides: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveBackfillOverrideStatus(StrEnum):
    """Where a adaptive backfill override is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AdaptiveBackfillOverride:
    """One adaptive backfill override, with what the planners need to act on it."""

    code: str
    label: str
    ratio: float
    priority: int
    archived: bool
    margin: float
    budget: float
    description: str
    active: bool
    name: str
    status: AdaptiveBackfillOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveBackfillOverrideStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveBackfillOverrideStatus) -> bool:
        match self.status:
            case AdaptiveBackfillOverrideStatus.PLANNED:
                match next_:
                    case AdaptiveBackfillOverrideStatus.IN_PROGRESS | AdaptiveBackfillOverrideStatus.COMPLETED:
                        return True
                return False
            case AdaptiveBackfillOverrideStatus.SCHEDULED:
                match next_:
                    case AdaptiveBackfillOverrideStatus.IN_PROGRESS:
                        return True
                return False
            case AdaptiveBackfillOverrideStatus.IN_PROGRESS:
                return next_ == AdaptiveBackfillOverrideStatus.COMPLETED or next_ == AdaptiveBackfillOverrideStatus.CANCELLED
            case AdaptiveBackfillOverrideStatus.COMPLETED:
                return next_ == AdaptiveBackfillOverrideStatus.CANCELLED
        return False

    def move_to(self, next_: AdaptiveBackfillOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive backfill override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'adaptive backfill override'} {self.code}"

    def net_load(self) -> float:
        return round(self.margin + self.budget, 2)

    def copy(self) -> AdaptiveBackfillOverride:
        return AdaptiveBackfillOverride(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            priority=self.priority,
            archived=self.archived,
            margin=self.margin,
            budget=self.budget,
            description=self.description,
            active=self.active,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_backfill_override(code: str, label: str) -> AdaptiveBackfillOverride:
    """Starts a adaptive backfill override in status planned."""
    return AdaptiveBackfillOverride(
        code=code,
        label=label,
        ratio=0.0,
        priority=0,
        archived=False,
        margin=0.0,
        budget=0.0,
        description="",
        active=False,
        name="",
        status=AdaptiveBackfillOverrideStatus.PLANNED,
    )


class AdaptiveBackfillOverrideStore(Protocol):
    """Keeps adaptive backfill overrides by code."""

    def find(self, code: str) -> AdaptiveBackfillOverride | None: ...

    def save(self, item: AdaptiveBackfillOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveBackfillOverride]: ...


@dataclass
class MemoryAdaptiveBackfillOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveBackfillOverride]
    order: list[str]

    def find(self, code: str) -> AdaptiveBackfillOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveBackfillOverride) -> None:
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

    def list(self) -> list[AdaptiveBackfillOverride]:
        out: list[AdaptiveBackfillOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_backfill_override_store() -> AdaptiveBackfillOverrideStore:
    return MemoryAdaptiveBackfillOverrideStore(items={}, order=[])


@dataclass
class CachedAdaptiveBackfillOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveBackfillOverrideStore
    entries: dict[str, AdaptiveBackfillOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveBackfillOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveBackfillOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveBackfillOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveBackfillOverride]:
        return self.inner.list()


def new_cached_adaptive_backfill_override_store(
    inner: MemoryAdaptiveBackfillOverrideStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveBackfillOverrideStore:
    return CachedAdaptiveBackfillOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveBackfillOverrideQuery:
    """Selects adaptive backfill overrides. Empty fields match all."""

    label: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveBackfillOverride) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveBackfillOverride]) -> list[AdaptiveBackfillOverride]:
        matched: list[AdaptiveBackfillOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_backfill_overrides(
    store: AdaptiveBackfillOverrideStore,
    query: AdaptiveBackfillOverrideQuery,
) -> list[AdaptiveBackfillOverride]:
    return query.apply(store.list())


class AdaptiveBackfillOverrideAdjuster(Protocol):
    """One step of the adaptive backfill override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveBackfillOverride, value: float) -> float: ...


@dataclass
class TieredAdaptiveBackfillOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveBackfillOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelAdaptiveBackfillOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: AdaptiveBackfillOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentAdaptiveBackfillOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveBackfillOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumAdaptiveBackfillOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveBackfillOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapAdaptiveBackfillOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveBackfillOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AdaptiveBackfillOverrideEngine:
    """Runs the adaptive backfill override steps in order and keeps a trace of each."""

    steps: list[AdaptiveBackfillOverrideAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveBackfillOverride) -> float:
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

    def evaluate_all(self, items: list[AdaptiveBackfillOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_backfill_override_engine() -> AdaptiveBackfillOverrideEngine:
    return AdaptiveBackfillOverrideEngine(
        steps=[TieredAdaptiveBackfillOverrideAdjuster(bounds=[1272.0, 6263.0, 6886.0], rates=[0.97, 1.11, 0.83]), LabelAdaptiveBackfillOverrideAdjuster(factors={"east": 0.92}), PercentAdaptiveBackfillOverrideAdjuster(percent=14.7), MinimumAdaptiveBackfillOverrideAdjuster(minimum=26.0), CapAdaptiveBackfillOverrideAdjuster(cap=7945.0)],
        trace=[],
        floor=4.0,
        ceiling=9031.4,
    )


@dataclass
class AdaptiveBackfillOverrideView:
    """How screens and exports show a adaptive backfill override."""

    code_text: str
    label: str
    ratio_text: str
    priority: str
    archived: str
    margin: str
    budget: str
    description_text: str
    active: str
    name_text: str
    status_label: str


def to_adaptive_backfill_override_view(item: AdaptiveBackfillOverride) -> AdaptiveBackfillOverrideView:
    return AdaptiveBackfillOverrideView(
        code_text=item.code,
        label=item.label,
        ratio_text=format(item.ratio, ".2f"),
        priority=str(item.priority),
        archived=f"{item.archived}",
        margin=format(item.margin, ".2f"),
        budget=format(item.budget, ".2f"),
        description_text=item.description,
        active=f"{item.active}",
        name_text=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_backfill_override_views(
    items: list[AdaptiveBackfillOverride],
) -> list[AdaptiveBackfillOverrideView]:
    views: list[AdaptiveBackfillOverrideView] = []
    for item in items:
        views.append(to_adaptive_backfill_override_view(item))
    return views


def sum_adaptive_backfill_override_view(view: AdaptiveBackfillOverrideView) -> float:
    parsed_ratio = float(view.ratio_text)
    parsed_priority = int(view.priority)
    parsed_margin = float(view.margin)
    return parsed_ratio + float(parsed_priority) + parsed_margin


@dataclass
class AdaptiveBackfillOverrideReport:
    """Totals of adaptive backfill overrides by label."""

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


def build_adaptive_backfill_override_report(
    title: str,
    items: list[AdaptiveBackfillOverride],
    clock: Clock,
) -> AdaptiveBackfillOverrideReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveBackfillOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_adaptive_backfill_override(score: float) -> str:
    """Names the band a adaptive backfill override score falls in."""
    if score < 31.2:
        return "minimal"
    if score < 54.5:
        return "low"
    if score < 87.9:
        return "high"
    return "medium"


def adaptive_backfill_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_adaptive_backfill_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
