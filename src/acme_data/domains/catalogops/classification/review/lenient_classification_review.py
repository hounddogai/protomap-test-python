"""Lenient classification reviews: the record, its stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LenientClassificationReviewStatus(StrEnum):
    """Where a lenient classification review is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LenientClassificationReview:
    """A lenient classification review as the classification team keeps it."""

    code: str
    title: str
    schema_version: int
    drift: float
    dataset_id: str
    locale: str
    attempts: int
    ceiling: float
    checksum: str
    priority: int
    status: LenientClassificationReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientClassificationReviewStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LenientClassificationReviewStatus) -> bool:
        match self.status:
            case LenientClassificationReviewStatus.PLANNED:
                return next_ == LenientClassificationReviewStatus.IN_PROGRESS
            case LenientClassificationReviewStatus.SCHEDULED:
                return next_ == LenientClassificationReviewStatus.IN_PROGRESS or next_ == LenientClassificationReviewStatus.CANCELLED
            case LenientClassificationReviewStatus.IN_PROGRESS:
                match next_:
                    case LenientClassificationReviewStatus.CANCELLED:
                        return True
                return False
            case LenientClassificationReviewStatus.COMPLETED:
                return next_ == LenientClassificationReviewStatus.CANCELLED
        return False

    def move_to(self, next_: LenientClassificationReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient classification review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'lenient classification review'} {self.code}"

    def effective_exposure(self) -> float:
        return round(self.ceiling + float(self.priority), 2)

    def copy(self) -> LenientClassificationReview:
        return LenientClassificationReview(
            code=self.code,
            title=self.title,
            schema_version=self.schema_version,
            drift=self.drift,
            dataset_id=self.dataset_id,
            locale=self.locale,
            attempts=self.attempts,
            ceiling=self.ceiling,
            checksum=self.checksum,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_lenient_classification_review(code: str, title: str) -> LenientClassificationReview:
    """Starts a lenient classification review in status planned."""
    return LenientClassificationReview(
        code=code,
        title=title,
        schema_version=0,
        drift=0.0,
        dataset_id="",
        locale="",
        attempts=0,
        ceiling=0.0,
        checksum="",
        priority=0,
        status=LenientClassificationReviewStatus.PLANNED,
    )


class LenientClassificationReviewStore(Protocol):
    """Keeps lenient classification reviews by code."""

    def find(self, code: str) -> LenientClassificationReview | None: ...

    def save(self, item: LenientClassificationReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientClassificationReview]: ...


@dataclass
class MemoryLenientClassificationReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientClassificationReview]
    order: list[str]

    def find(self, code: str) -> LenientClassificationReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientClassificationReview) -> None:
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

    def list(self) -> list[LenientClassificationReview]:
        out: list[LenientClassificationReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_classification_review_store() -> LenientClassificationReviewStore:
    return MemoryLenientClassificationReviewStore(items={}, order=[])


@dataclass
class CachedLenientClassificationReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientClassificationReviewStore
    entries: dict[str, LenientClassificationReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientClassificationReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientClassificationReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientClassificationReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientClassificationReview]:
        return self.inner.list()


def new_cached_lenient_classification_review_store(
    inner: MemoryLenientClassificationReviewStore,
    ttl: int,
    clock: Clock,
) -> LenientClassificationReviewStore:
    return CachedLenientClassificationReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientClassificationReviewQuery:
    """Selects lenient classification reviews. Empty fields match all."""

    locale: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientClassificationReview) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientClassificationReview]) -> list[LenientClassificationReview]:
        matched: list[LenientClassificationReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_classification_reviews(
    store: LenientClassificationReviewStore,
    query: LenientClassificationReviewQuery,
) -> list[LenientClassificationReview]:
    return query.apply(store.list())


@dataclass
class LenientClassificationReviewView:
    """How screens and exports show a lenient classification review."""

    code: str
    title_text: str
    schema_version: str
    drift: str
    dataset_id_text: str
    locale_text: str
    attempts: str
    ceiling: str
    checksum: str
    priority_text: str
    status_label: str


def to_lenient_classification_review_view(item: LenientClassificationReview) -> LenientClassificationReviewView:
    return LenientClassificationReviewView(
        code=item.code,
        title_text=item.title,
        schema_version=str(item.schema_version),
        drift=format(item.drift, ".2f"),
        dataset_id_text=item.dataset_id,
        locale_text=item.locale,
        attempts=str(item.attempts),
        ceiling=format(item.ceiling, ".2f"),
        checksum=truncate(item.checksum, 40),
        priority_text=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_classification_review_views(
    items: list[LenientClassificationReview],
) -> list[LenientClassificationReviewView]:
    views: list[LenientClassificationReviewView] = []
    for item in items:
        views.append(to_lenient_classification_review_view(item))
    return views


def sum_lenient_classification_review_view(view: LenientClassificationReviewView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_drift = float(view.drift)
    parsed_attempts = int(view.attempts)
    return float(parsed_schema_version) + parsed_drift + float(parsed_attempts)


def lenient_classification_review_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def lenient_classification_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.44
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_lenient_classification_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-classification-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_classification_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 36101.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 36101.0:
            break
        spent += amount
        accepted += 1
    return accepted
