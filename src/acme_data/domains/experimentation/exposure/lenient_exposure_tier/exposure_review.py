"""Exposure reviews: the record, its stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExposureReviewStatus(StrEnum):
    """Where a exposure review is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ExposureReview:
    """A exposure review. Its code is unique within a tenant."""

    code: str
    name: str
    schema_version: int
    cost: float
    watermark: int
    checksum: str
    bytes_scanned: int
    title: str
    null_ratio: float
    quantity: int
    status: ExposureReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureReviewStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ExposureReviewStatus) -> bool:
        match self.status:
            case ExposureReviewStatus.NEW:
                match next_:
                    case ExposureReviewStatus.QUEUED | ExposureReviewStatus.FAILED:
                        return True
                return False
            case ExposureReviewStatus.QUEUED:
                match next_:
                    case ExposureReviewStatus.RUNNING | ExposureReviewStatus.FAILED:
                        return True
                return False
            case ExposureReviewStatus.RUNNING:
                match next_:
                    case ExposureReviewStatus.DONE | ExposureReviewStatus.FAILED:
                        return True
                return False
            case ExposureReviewStatus.DONE:
                return next_ == ExposureReviewStatus.FAILED
        return False

    def move_to(self, next_: ExposureReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'exposure review'} {self.code}"

    def weighted_total(self) -> float:
        return round(self.null_ratio * float(self.quantity), 2)

    def copy(self) -> ExposureReview:
        return ExposureReview(
            code=self.code,
            name=self.name,
            schema_version=self.schema_version,
            cost=self.cost,
            watermark=self.watermark,
            checksum=self.checksum,
            bytes_scanned=self.bytes_scanned,
            title=self.title,
            null_ratio=self.null_ratio,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_exposure_review(code: str, name: str) -> ExposureReview:
    """Starts a exposure review in status new."""
    return ExposureReview(
        code=code,
        name=name,
        schema_version=0,
        cost=0.0,
        watermark=0,
        checksum="",
        bytes_scanned=0,
        title="",
        null_ratio=0.0,
        quantity=0,
        status=ExposureReviewStatus.NEW,
    )


class ExposureReviewStore(Protocol):
    """Keeps exposure reviews by code."""

    def find(self, code: str) -> ExposureReview | None: ...

    def save(self, item: ExposureReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExposureReview]: ...


@dataclass
class MemoryExposureReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExposureReview]
    order: list[str]

    def find(self, code: str) -> ExposureReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExposureReview) -> None:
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

    def list(self) -> list[ExposureReview]:
        out: list[ExposureReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_exposure_review_store() -> ExposureReviewStore:
    return MemoryExposureReviewStore(items={}, order=[])


@dataclass
class CachedExposureReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExposureReviewStore
    entries: dict[str, ExposureReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExposureReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExposureReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExposureReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExposureReview]:
        return self.inner.list()


def new_cached_exposure_review_store(
    inner: MemoryExposureReviewStore,
    ttl: int,
    clock: Clock,
) -> ExposureReviewStore:
    return CachedExposureReviewStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExposureReviewQuery:
    """Selects exposure reviews. Empty fields match all."""

    name: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExposureReview) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExposureReview]) -> list[ExposureReview]:
        matched: list[ExposureReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_exposure_reviews(store: ExposureReviewStore, query: ExposureReviewQuery) -> list[ExposureReview]:
    return query.apply(store.list())


@dataclass
class ExposureReviewReport:
    """Totals of exposure reviews by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_exposure_review_report(title: str, items: list[ExposureReview], clock: Clock) -> ExposureReviewReport:
    groups: dict[str, list[ExposureReview]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExposureReview] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return ExposureReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def exposure_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 39743.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 39743.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_exposure_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("exposure-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_exposure_review(score: float) -> str:
    """Names the band a exposure review score falls in."""
    if score < 30.0:
        return "low"
    if score < 70.5:
        return "ok"
    if score < 80.1:
        return "minimal"
    if score < 92.3:
        return "medium"
    return "watch"


def merge_exposure_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
