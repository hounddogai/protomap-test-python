"""Primary metric items: the record, its stores, calculation, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.policy.lenient_guardrail_schedule import (
    LenientGuardrailSchedule,
    normalize_lenient_guardrail_schedule_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PrimaryMetricItemStatus(StrEnum):
    """Where a primary metric item is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PrimaryMetricItem:
    """A primary metric item as the metric team keeps it."""

    code: str
    title: str
    locale: str
    partition: str
    tags: list[str]
    name: str
    margin: float
    status: PrimaryMetricItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryMetricItemStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PrimaryMetricItemStatus) -> bool:
        match self.status:
            case PrimaryMetricItemStatus.NEW:
                match next_:
                    case PrimaryMetricItemStatus.RUNNING | PrimaryMetricItemStatus.DONE:
                        return True
                return False
            case PrimaryMetricItemStatus.QUEUED:
                return next_ == PrimaryMetricItemStatus.RUNNING or next_ == PrimaryMetricItemStatus.FAILED
            case PrimaryMetricItemStatus.RUNNING:
                return next_ == PrimaryMetricItemStatus.FAILED
            case PrimaryMetricItemStatus.DONE:
                return next_ == PrimaryMetricItemStatus.FAILED
        return False

    def move_to(self, next_: PrimaryMetricItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary metric item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'primary metric item'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.margin

    def copy(self) -> PrimaryMetricItem:
        return PrimaryMetricItem(
            code=self.code,
            title=self.title,
            locale=self.locale,
            partition=self.partition,
            tags=self.tags,
            name=self.name,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_primary_metric_item(code: str, title: str) -> PrimaryMetricItem:
    """Starts a primary metric item in status new."""
    return PrimaryMetricItem(
        code=code,
        title=title,
        locale="",
        partition="",
        tags=[],
        name="",
        margin=0.0,
        status=PrimaryMetricItemStatus.NEW,
    )


class PrimaryMetricItemStore(Protocol):
    """Keeps primary metric items by code."""

    def find(self, code: str) -> PrimaryMetricItem | None: ...

    def save(self, item: PrimaryMetricItem) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryMetricItem]: ...


@dataclass
class MemoryPrimaryMetricItemStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryMetricItem]
    order: list[str]

    def find(self, code: str) -> PrimaryMetricItem | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryMetricItem) -> None:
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

    def list(self) -> list[PrimaryMetricItem]:
        out: list[PrimaryMetricItem] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_metric_item_store() -> PrimaryMetricItemStore:
    return MemoryPrimaryMetricItemStore(items={}, order=[])


@dataclass
class CachedPrimaryMetricItemStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryMetricItemStore
    entries: dict[str, PrimaryMetricItem]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryMetricItem | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryMetricItem | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryMetricItem) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryMetricItem]:
        return self.inner.list()


def new_cached_primary_metric_item_store(
    inner: MemoryPrimaryMetricItemStore,
    ttl: int,
    clock: Clock,
) -> PrimaryMetricItemStore:
    return CachedPrimaryMetricItemStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PrimaryMetricItemQuery:
    """Selects primary metric items. Empty fields match all."""

    locale: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryMetricItem) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryMetricItem]) -> list[PrimaryMetricItem]:
        matched: list[PrimaryMetricItem] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_metric_items(
    store: PrimaryMetricItemStore,
    query: PrimaryMetricItemQuery,
) -> list[PrimaryMetricItem]:
    return query.apply(store.list())


class PrimaryMetricItemModifier(Protocol):
    """One step of the primary metric item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryMetricItem, value: float) -> float: ...


@dataclass
class FlaggedPrimaryMetricItemAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryMetricItem, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentPrimaryMetricItemAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryMetricItem, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPrimaryMetricItemAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryMetricItem, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumPrimaryMetricItemAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryMetricItem, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LocalePrimaryMetricItemAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: PrimaryMetricItem, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimaryMetricItemEngine:
    """Runs the primary metric item steps in order and keeps a trace of each."""

    steps: list[PrimaryMetricItemModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryMetricItem) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[PrimaryMetricItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_metric_item_engine(flags: Registry) -> PrimaryMetricItemEngine:
    return PrimaryMetricItemEngine(
        steps=[FlaggedPrimaryMetricItemAdjuster(flags=flags, flag="primary-metric-item-global", percent=3.0), PercentPrimaryMetricItemAdjuster(percent=20.0), RoundingPrimaryMetricItemAdjuster(step=0.05), MinimumPrimaryMetricItemAdjuster(minimum=34.7), LocalePrimaryMetricItemAdjuster(factors={"north": 1.38})],
        trace=[],
        floor=2.9,
        ceiling=68790.0,
    )


@dataclass
class PrimaryMetricItemView:
    """How screens and exports show a primary metric item."""

    code_text: str
    title_text: str
    locale: str
    partition: str
    name: str
    margin: str
    status_label: str


def to_primary_metric_item_view(item: PrimaryMetricItem) -> PrimaryMetricItemView:
    return PrimaryMetricItemView(
        code_text=item.code,
        title_text=item.title,
        locale=item.locale,
        partition=item.partition,
        name=item.name,
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_primary_metric_item_views(items: list[PrimaryMetricItem]) -> list[PrimaryMetricItemView]:
    views: list[PrimaryMetricItemView] = []
    for item in items:
        views.append(to_primary_metric_item_view(item))
    return views


def sum_primary_metric_item_view(view: PrimaryMetricItemView) -> float:
    parsed_margin = float(view.margin)
    return parsed_margin


def merge_primary_metric_item_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_metric_item_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.61
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def primary_metric_item_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def probe_primary_metric_item() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-metric-item")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_lenient_guardrail_schedules_for_item(items: list[LenientGuardrailSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_primary_metric_items_from_schedule(items: list[LenientGuardrailSchedule]) -> list[PrimaryMetricItem]:
    out: list[PrimaryMetricItem] = []
    for item in items:
        derived = new_primary_metric_item(item.code + "-next", item.label())
        out.append(derived)
    return out


def derive_primary_metric_item(item: PrimaryMetricItem) -> str:
    return normalize_lenient_guardrail_schedule_code(item.code)
