"""Default budget items: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultBudgetItemStatus(StrEnum):
    """Where a default budget item is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DefaultBudgetItem:
    """The record of a default budget item and its current status."""

    code: str
    title: str
    margin: float
    summary: str
    rate: float
    segment: str
    status: DefaultBudgetItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultBudgetItemStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DefaultBudgetItemStatus) -> bool:
        match self.status:
            case DefaultBudgetItemStatus.NEW:
                match next_:
                    case DefaultBudgetItemStatus.QUEUED | DefaultBudgetItemStatus.FAILED:
                        return True
                return False
            case DefaultBudgetItemStatus.QUEUED:
                match next_:
                    case DefaultBudgetItemStatus.FAILED:
                        return True
                return False
            case DefaultBudgetItemStatus.RUNNING:
                return next_ == DefaultBudgetItemStatus.DONE or next_ == DefaultBudgetItemStatus.FAILED
            case DefaultBudgetItemStatus.DONE:
                match next_:
                    case DefaultBudgetItemStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultBudgetItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default budget item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'default budget item'} {self.code}"

    def adjusted_load(self) -> float:
        return round(self.margin * self.rate, 2)

    def copy(self) -> DefaultBudgetItem:
        return DefaultBudgetItem(
            code=self.code,
            title=self.title,
            margin=self.margin,
            summary=self.summary,
            rate=self.rate,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_default_budget_item(code: str, title: str) -> DefaultBudgetItem:
    """Starts a default budget item in status new."""
    return DefaultBudgetItem(
        code=code,
        title=title,
        margin=0.0,
        summary="",
        rate=0.0,
        segment="",
        status=DefaultBudgetItemStatus.NEW,
    )


class DefaultBudgetItemStore(Protocol):
    """Keeps default budget items by code."""

    def find(self, code: str) -> DefaultBudgetItem | None: ...

    def save(self, item: DefaultBudgetItem) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultBudgetItem]: ...


@dataclass
class MemoryDefaultBudgetItemStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultBudgetItem]
    order: list[str]

    def find(self, code: str) -> DefaultBudgetItem | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultBudgetItem) -> None:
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

    def list(self) -> list[DefaultBudgetItem]:
        out: list[DefaultBudgetItem] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_budget_item_store() -> DefaultBudgetItemStore:
    return MemoryDefaultBudgetItemStore(items={}, order=[])


@dataclass
class CachedDefaultBudgetItemStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultBudgetItemStore
    entries: dict[str, DefaultBudgetItem]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultBudgetItem | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultBudgetItem | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultBudgetItem) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultBudgetItem]:
        return self.inner.list()


def new_cached_default_budget_item_store(
    inner: MemoryDefaultBudgetItemStore,
    ttl: int,
    clock: Clock,
) -> DefaultBudgetItemStore:
    return CachedDefaultBudgetItemStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DefaultBudgetItemQuery:
    """Selects default budget items. Empty fields match all."""

    segment: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultBudgetItem) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultBudgetItem]) -> list[DefaultBudgetItem]:
        matched: list[DefaultBudgetItem] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_budget_items(
    store: DefaultBudgetItemStore,
    query: DefaultBudgetItemQuery,
) -> list[DefaultBudgetItem]:
    return query.apply(store.list())


class DefaultBudgetItemModifier(Protocol):
    """One step of the default budget item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultBudgetItem, value: float) -> float: ...


@dataclass
class CapDefaultBudgetItemAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultBudgetItem, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SegmentDefaultBudgetItemAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: DefaultBudgetItem, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedDefaultBudgetItemAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultBudgetItem, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDefaultBudgetItemAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultBudgetItem, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DefaultBudgetItemEngine:
    """Runs the default budget item steps in order and keeps a trace of each."""

    steps: list[DefaultBudgetItemModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultBudgetItem) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultBudgetItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_budget_item_engine(flags: Registry) -> DefaultBudgetItemEngine:
    return DefaultBudgetItemEngine(
        steps=[CapDefaultBudgetItemAdjuster(cap=8534.0), SegmentDefaultBudgetItemAdjuster(factors={"north": 1.32, "south": 1.36, "west": 1.39}), FlaggedDefaultBudgetItemAdjuster(flags=flags, flag="default-budget-item-capped", percent=-1.5), TieredDefaultBudgetItemAdjuster(bounds=[5045.0, 5756.0, 6033.0], rates=[0.85, 0.85, 0.97])],
        trace=[],
        floor=3.0,
        ceiling=15310.7,
    )


@dataclass
class DefaultBudgetItemView:
    """How screens and exports show a default budget item."""

    code: str
    title: str
    margin_text: str
    summary: str
    rate_text: str
    segment: str
    status_label: str


def to_default_budget_item_view(item: DefaultBudgetItem) -> DefaultBudgetItemView:
    return DefaultBudgetItemView(
        code=item.code,
        title=item.title,
        margin_text=format(item.margin, ".2f"),
        summary=item.summary,
        rate_text=format(item.rate, ".2f"),
        segment=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_default_budget_item_views(items: list[DefaultBudgetItem]) -> list[DefaultBudgetItemView]:
    views: list[DefaultBudgetItemView] = []
    for item in items:
        views.append(to_default_budget_item_view(item))
    return views


def sum_default_budget_item_view(view: DefaultBudgetItemView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_rate = float(view.rate_text)
    return parsed_margin + parsed_rate


@dataclass
class DefaultBudgetItemReport:
    """Totals of default budget items by segment."""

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


def build_default_budget_item_report(
    title: str,
    items: list[DefaultBudgetItem],
    clock: Clock,
) -> DefaultBudgetItemReport:
    groups: dict[str, list[DefaultBudgetItem]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultBudgetItem] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return DefaultBudgetItemReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_default_budget_item() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-budget-item")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_default_budget_item_code(code: str) -> str:
    """Puts a default budget item code in its canonical DBI- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DBI-"):
        return clean
    return f"DBI-{clean.replace(' ', '-')}"


def default_budget_item_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.44
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_default_budget_item(score: float) -> str:
    """Names the band a default budget item score falls in."""
    if score < 29.5:
        return "low"
    if score < 34.8:
        return "minimal"
    if score < 80.4:
        return "watch"
    if score < 97.9:
        return "critical"
    return "elevated"
