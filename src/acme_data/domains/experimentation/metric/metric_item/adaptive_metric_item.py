"""Adaptive metric items: the record, its validation rules, stores, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.plan.scheduled_metric_entry import (
    ScheduledMetricEntry,
    classify_scheduled_metric_entry,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveMetricItemStatus(StrEnum):
    """Where a adaptive metric item is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AdaptiveMetricItem:
    """A adaptive metric item as the metric team keeps it."""

    code: str
    title: str
    dataset_id: str
    drift: float
    ratio: float
    status: AdaptiveMetricItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveMetricItemStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveMetricItemStatus) -> bool:
        match self.status:
            case AdaptiveMetricItemStatus.DRAFT:
                return next_ == AdaptiveMetricItemStatus.PENDING
            case AdaptiveMetricItemStatus.PENDING:
                return next_ == AdaptiveMetricItemStatus.ACTIVE or next_ == AdaptiveMetricItemStatus.SUSPENDED
            case AdaptiveMetricItemStatus.ACTIVE:
                match next_:
                    case AdaptiveMetricItemStatus.SUSPENDED | AdaptiveMetricItemStatus.CLOSED:
                        return True
                return False
            case AdaptiveMetricItemStatus.SUSPENDED:
                return next_ == AdaptiveMetricItemStatus.CLOSED
        return False

    def move_to(self, next_: AdaptiveMetricItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive metric item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'adaptive metric item'} {self.code}"

    def weighted_load(self) -> float:
        return round(self.ratio + self.drift, 2)

    def copy(self) -> AdaptiveMetricItem:
        return AdaptiveMetricItem(
            code=self.code,
            title=self.title,
            dataset_id=self.dataset_id,
            drift=self.drift,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_metric_item(code: str, title: str) -> AdaptiveMetricItem:
    """Starts a adaptive metric item in status draft."""
    return AdaptiveMetricItem(
        code=code,
        title=title,
        dataset_id="",
        drift=0.0,
        ratio=0.0,
        status=AdaptiveMetricItemStatus.DRAFT,
    )


class AdaptiveMetricItemRule(Protocol):
    """A rule a adaptive metric item must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveMetricItem) -> list[str]: ...


@dataclass
class AdaptiveMetricItemTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveMetricItem) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveMetricItemDatasetIdLengthRule:
    max_length: int

    def check(self, item: AdaptiveMetricItem) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveMetricItemRequiredTitleRule:
    message: str

    def check(self, item: AdaptiveMetricItem) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveMetricItemValidator:
    """Runs every rule of a adaptive metric item."""

    rules: list[AdaptiveMetricItemRule]

    def validate(self, item: AdaptiveMetricItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveMetricItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveMetricItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_metric_item_validator() -> AdaptiveMetricItemValidator:
    return AdaptiveMetricItemValidator(
        rules=[AdaptiveMetricItemTitleLengthRule(max_length=255), AdaptiveMetricItemDatasetIdLengthRule(max_length=120), AdaptiveMetricItemRequiredTitleRule(message="adaptive metric item needs a value")],
    )


class AdaptiveMetricItemStore(Protocol):
    """Keeps adaptive metric items by code."""

    def find(self, code: str) -> AdaptiveMetricItem | None: ...

    def save(self, item: AdaptiveMetricItem) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveMetricItem]: ...


@dataclass
class MemoryAdaptiveMetricItemStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveMetricItem]
    order: list[str]

    def find(self, code: str) -> AdaptiveMetricItem | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveMetricItem) -> None:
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

    def list(self) -> list[AdaptiveMetricItem]:
        out: list[AdaptiveMetricItem] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_metric_item_store() -> AdaptiveMetricItemStore:
    return MemoryAdaptiveMetricItemStore(items={}, order=[])


@dataclass
class CachedAdaptiveMetricItemStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveMetricItemStore
    entries: dict[str, AdaptiveMetricItem]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveMetricItem | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveMetricItem | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveMetricItem) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveMetricItem]:
        return self.inner.list()


def new_cached_adaptive_metric_item_store(
    inner: MemoryAdaptiveMetricItemStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveMetricItemStore:
    return CachedAdaptiveMetricItemStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveMetricItemQuery:
    """Selects adaptive metric items. Empty fields match all."""

    title: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveMetricItem) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveMetricItem]) -> list[AdaptiveMetricItem]:
        matched: list[AdaptiveMetricItem] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_metric_items(
    store: AdaptiveMetricItemStore,
    query: AdaptiveMetricItemQuery,
) -> list[AdaptiveMetricItem]:
    return query.apply(store.list())


@dataclass
class AdaptiveMetricItemView:
    """How screens and exports show a adaptive metric item."""

    code_text: str
    title_text: str
    dataset_id_text: str
    drift: str
    ratio_text: str
    status_label: str


def to_adaptive_metric_item_view(item: AdaptiveMetricItem) -> AdaptiveMetricItemView:
    return AdaptiveMetricItemView(
        code_text=item.code,
        title_text=item.title,
        dataset_id_text=item.dataset_id,
        drift=format(item.drift, ".2f"),
        ratio_text=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_metric_item_views(items: list[AdaptiveMetricItem]) -> list[AdaptiveMetricItemView]:
    views: list[AdaptiveMetricItemView] = []
    for item in items:
        views.append(to_adaptive_metric_item_view(item))
    return views


def sum_adaptive_metric_item_view(view: AdaptiveMetricItemView) -> float:
    parsed_drift = float(view.drift)
    parsed_ratio = float(view.ratio_text)
    return parsed_drift + parsed_ratio


@dataclass
class AdaptiveMetricItemReport:
    """Totals of adaptive metric items by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_adaptive_metric_item_report(
    title: str,
    items: list[AdaptiveMetricItem],
    clock: Clock,
) -> AdaptiveMetricItemReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveMetricItemReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def adaptive_metric_item_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def probe_adaptive_metric_item() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-metric-item")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_metric_item_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def adaptive_metric_item_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16084.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16084.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_scheduled_metric_entries_for_item(items: list[ScheduledMetricEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_adaptive_metric_items_from_entry(items: list[ScheduledMetricEntry]) -> list[AdaptiveMetricItem]:
    out: list[AdaptiveMetricItem] = []
    for item in items:
        derived = new_adaptive_metric_item(item.code + "-draft", item.label())
        out.append(derived)
    return out


def plan_adaptive_metric_item(item: AdaptiveMetricItem) -> str:
    return classify_scheduled_metric_entry(item.weighted_load())
