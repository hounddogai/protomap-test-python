"""Tiered training run reviews: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredTrainingRunReviewStatus(StrEnum):
    """Where a tiered training run review is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TieredTrainingRunReview:
    """A tiered training run review as the training run team keeps it."""

    code: str
    title: str
    name: str
    window_days: int
    notes: str
    tags: list[str]
    status: TieredTrainingRunReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredTrainingRunReviewStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TieredTrainingRunReviewStatus) -> bool:
        match self.status:
            case TieredTrainingRunReviewStatus.DRAFT:
                match next_:
                    case TieredTrainingRunReviewStatus.ACTIVE | TieredTrainingRunReviewStatus.SUSPENDED:
                        return True
                return False
            case TieredTrainingRunReviewStatus.PENDING:
                match next_:
                    case TieredTrainingRunReviewStatus.ACTIVE:
                        return True
                return False
            case TieredTrainingRunReviewStatus.ACTIVE:
                match next_:
                    case TieredTrainingRunReviewStatus.CLOSED:
                        return True
                return False
            case TieredTrainingRunReviewStatus.SUSPENDED:
                match next_:
                    case TieredTrainingRunReviewStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredTrainingRunReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered training run review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.window_days)

    def copy(self) -> TieredTrainingRunReview:
        return TieredTrainingRunReview(
            code=self.code,
            title=self.title,
            name=self.name,
            window_days=self.window_days,
            notes=self.notes,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_training_run_review(code: str, title: str) -> TieredTrainingRunReview:
    """Starts a tiered training run review in status draft."""
    return TieredTrainingRunReview(
        code=code,
        title=title,
        name="",
        window_days=0,
        notes="",
        tags=[],
        status=TieredTrainingRunReviewStatus.DRAFT,
    )


class TieredTrainingRunReviewStore(Protocol):
    """Keeps tiered training run reviews by code."""

    def find(self, code: str) -> TieredTrainingRunReview | None: ...

    def save(self, item: TieredTrainingRunReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredTrainingRunReview]: ...


@dataclass
class MemoryTieredTrainingRunReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredTrainingRunReview]
    order: list[str]

    def find(self, code: str) -> TieredTrainingRunReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredTrainingRunReview) -> None:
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

    def list(self) -> list[TieredTrainingRunReview]:
        out: list[TieredTrainingRunReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_training_run_review_store() -> TieredTrainingRunReviewStore:
    return MemoryTieredTrainingRunReviewStore(items={}, order=[])


@dataclass
class CachedTieredTrainingRunReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredTrainingRunReviewStore
    entries: dict[str, TieredTrainingRunReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredTrainingRunReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredTrainingRunReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredTrainingRunReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredTrainingRunReview]:
        return self.inner.list()


def new_cached_tiered_training_run_review_store(
    inner: MemoryTieredTrainingRunReviewStore,
    ttl: int,
    clock: Clock,
) -> TieredTrainingRunReviewStore:
    return CachedTieredTrainingRunReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredTrainingRunReviewQuery:
    """Selects tiered training run reviews. Empty fields match all."""

    title: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredTrainingRunReview) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredTrainingRunReview]) -> list[TieredTrainingRunReview]:
        matched: list[TieredTrainingRunReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_training_run_reviews(
    store: TieredTrainingRunReviewStore,
    query: TieredTrainingRunReviewQuery,
) -> list[TieredTrainingRunReview]:
    return query.apply(store.list())


class TieredTrainingRunReviewAdjuster(Protocol):
    """One step of the tiered training run review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredTrainingRunReview, value: float) -> float: ...


@dataclass
class TitleTieredTrainingRunReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: TieredTrainingRunReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredTrainingRunReviewWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: TieredTrainingRunReview, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class CapTieredTrainingRunReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredTrainingRunReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredTrainingRunReviewEngine:
    """Runs the tiered training run review steps in order and keeps a trace of each."""

    steps: list[TieredTrainingRunReviewAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredTrainingRunReview) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredTrainingRunReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_training_run_review_engine() -> TieredTrainingRunReviewEngine:
    return TieredTrainingRunReviewEngine(
        steps=[TitleTieredTrainingRunReviewAdjuster(factors={"west": 1.37, "online": 1.13, "south": 1.02}), TieredTrainingRunReviewWindowDaysOffsetAdjuster(weight=1.32), CapTieredTrainingRunReviewAdjuster(cap=19254.0)],
        trace=[],
        floor=2.0,
        ceiling=85228.2,
    )


@dataclass
class TieredTrainingRunReviewReport:
    """Totals of tiered training run reviews by title."""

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


def build_tiered_training_run_review_report(
    title: str,
    items: list[TieredTrainingRunReview],
    clock: Clock,
) -> TieredTrainingRunReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return TieredTrainingRunReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_tiered_training_run_review(score: float) -> str:
    """Names the band a tiered training run review score falls in."""
    if score < 55.0:
        return "high"
    if score < 59.3:
        return "medium"
    if score < 60.8:
        return "ok"
    if score < 88.7:
        return "critical"
    return "low"


def tiered_training_run_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 54691.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 54691.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_tiered_training_run_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_training_run_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.2
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
