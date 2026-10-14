"""Primary schema drafts: the record, its stores, calculation, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.topic_exception.capped_topic_exception import CappedTopicException
from acme_data.domains.streaming.topic.topic_exception.topic_notice import classify_topic_notice
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimarySchemaDraftStatus(StrEnum):
    """Where a primary schema draft is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PrimarySchemaDraft:
    """A primary schema draft. Its code is unique within a tenant."""

    code: str
    title: str
    capacity: int
    threshold: float
    watermark: int
    grace_days: int
    source: str
    discount: float
    model_id: str
    status: PrimarySchemaDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimarySchemaDraftStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PrimarySchemaDraftStatus) -> bool:
        match self.status:
            case PrimarySchemaDraftStatus.NEW:
                return next_ == PrimarySchemaDraftStatus.QUEUED
            case PrimarySchemaDraftStatus.QUEUED:
                return next_ == PrimarySchemaDraftStatus.RUNNING
            case PrimarySchemaDraftStatus.RUNNING:
                return next_ == PrimarySchemaDraftStatus.DONE or next_ == PrimarySchemaDraftStatus.FAILED
            case PrimarySchemaDraftStatus.DONE:
                return next_ == PrimarySchemaDraftStatus.FAILED
        return False

    def move_to(self, next_: PrimarySchemaDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary schema draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_exposure(self) -> float:
        return round(float(self.capacity) * self.threshold, 2)

    def copy(self) -> PrimarySchemaDraft:
        return PrimarySchemaDraft(
            code=self.code,
            title=self.title,
            capacity=self.capacity,
            threshold=self.threshold,
            watermark=self.watermark,
            grace_days=self.grace_days,
            source=self.source,
            discount=self.discount,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_primary_schema_draft(code: str, title: str) -> PrimarySchemaDraft:
    """Starts a primary schema draft in status new."""
    return PrimarySchemaDraft(
        code=code,
        title=title,
        capacity=0,
        threshold=0.0,
        watermark=0,
        grace_days=0,
        source="",
        discount=0.0,
        model_id="",
        status=PrimarySchemaDraftStatus.NEW,
    )


class PrimarySchemaDraftStore(Protocol):
    """Keeps primary schema drafts by code."""

    def find(self, code: str) -> PrimarySchemaDraft | None: ...

    def save(self, item: PrimarySchemaDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimarySchemaDraft]: ...


@dataclass
class MemoryPrimarySchemaDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimarySchemaDraft]
    order: list[str]

    def find(self, code: str) -> PrimarySchemaDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimarySchemaDraft) -> None:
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

    def list(self) -> list[PrimarySchemaDraft]:
        out: list[PrimarySchemaDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_schema_draft_store() -> PrimarySchemaDraftStore:
    return MemoryPrimarySchemaDraftStore(items={}, order=[])


@dataclass
class CachedPrimarySchemaDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimarySchemaDraftStore
    entries: dict[str, PrimarySchemaDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimarySchemaDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimarySchemaDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimarySchemaDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimarySchemaDraft]:
        return self.inner.list()


def new_cached_primary_schema_draft_store(
    inner: MemoryPrimarySchemaDraftStore,
    ttl: int,
    clock: Clock,
) -> PrimarySchemaDraftStore:
    return CachedPrimarySchemaDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimarySchemaDraftQuery:
    """Selects primary schema drafts. Empty fields match all."""

    source: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimarySchemaDraft) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimarySchemaDraft]) -> list[PrimarySchemaDraft]:
        matched: list[PrimarySchemaDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_schema_drafts(
    store: PrimarySchemaDraftStore,
    query: PrimarySchemaDraftQuery,
) -> list[PrimarySchemaDraft]:
    return query.apply(store.list())


class PrimarySchemaDraftModifier(Protocol):
    """One step of the primary schema draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimarySchemaDraft, value: float) -> float: ...


@dataclass
class CapPrimarySchemaDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimarySchemaDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumPrimarySchemaDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimarySchemaDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentPrimarySchemaDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimarySchemaDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourcePrimarySchemaDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: PrimarySchemaDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimarySchemaDraftEngine:
    """Runs the primary schema draft steps in order and keeps a trace of each."""

    steps: list[PrimarySchemaDraftModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PrimarySchemaDraft) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimarySchemaDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_primary_schema_draft_engine() -> PrimarySchemaDraftEngine:
    return PrimarySchemaDraftEngine(
        steps=[CapPrimarySchemaDraftAdjuster(cap=40158.0), MinimumPrimarySchemaDraftAdjuster(minimum=23.5), PercentPrimarySchemaDraftAdjuster(percent=16.7), SourcePrimarySchemaDraftAdjuster(factors={"central": 0.8, "north": 1.18, "south": 1.1})],
        trace=[],
        floor=4.2,
        ceiling=43708.9,
    )


@dataclass
class PrimarySchemaDraftView:
    """How screens and exports show a primary schema draft."""

    code: str
    title: str
    capacity: str
    threshold: str
    watermark_text: str
    grace_days: str
    source_text: str
    discount: str
    model_id_text: str
    status_label: str


def to_primary_schema_draft_view(item: PrimarySchemaDraft) -> PrimarySchemaDraftView:
    return PrimarySchemaDraftView(
        code=item.code,
        title=truncate(item.title, 64),
        capacity=str(item.capacity),
        threshold=format(item.threshold, ".2f"),
        watermark_text=str(item.watermark),
        grace_days=str(item.grace_days),
        source_text=truncate(item.source, 120),
        discount=format(item.discount, ".2f"),
        model_id_text=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_primary_schema_draft_views(items: list[PrimarySchemaDraft]) -> list[PrimarySchemaDraftView]:
    views: list[PrimarySchemaDraftView] = []
    for item in items:
        views.append(to_primary_schema_draft_view(item))
    return views


def sum_primary_schema_draft_view(view: PrimarySchemaDraftView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_threshold = float(view.threshold)
    parsed_watermark = int(view.watermark_text)
    return float(parsed_capacity) + parsed_threshold + float(parsed_watermark)


@dataclass
class PrimarySchemaDraftReport:
    """Totals of primary schema drafts by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_primary_schema_draft_report(
    title: str,
    items: list[PrimarySchemaDraft],
    clock: Clock,
) -> PrimarySchemaDraftReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return PrimarySchemaDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_schema_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 1160.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 1160.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_primary_schema_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_primary_schema_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-schema-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def primary_schema_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.87
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_capped_topic_exceptions_for_draft(items: list[CappedTopicException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_primary_schema_drafts_from_exception(items: list[CappedTopicException]) -> list[PrimarySchemaDraft]:
    out: list[PrimarySchemaDraft] = []
    for item in items:
        derived = new_primary_schema_draft(item.code + "-plan", item.label())
        out.append(derived)
    return out


def estimate_primary_schema_draft(item: PrimarySchemaDraft) -> str:
    return classify_topic_notice(item.adjusted_exposure())
