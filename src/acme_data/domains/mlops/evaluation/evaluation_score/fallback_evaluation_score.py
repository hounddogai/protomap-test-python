"""Fallback evaluation scores: the record, its stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class FallbackEvaluationScoreStatus(StrEnum):
    """Where a fallback evaluation score is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackEvaluationScore:
    """A fallback evaluation score. Its code is unique within a tenant."""

    code: str
    name: str
    amount: float
    grace_days: int
    pinned: bool
    segment: str
    status: FallbackEvaluationScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackEvaluationScoreStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackEvaluationScoreStatus) -> bool:
        match self.status:
            case FallbackEvaluationScoreStatus.CREATED:
                match next_:
                    case FallbackEvaluationScoreStatus.PUBLISHED:
                        return True
                return False
            case FallbackEvaluationScoreStatus.VALIDATED:
                return next_ == FallbackEvaluationScoreStatus.PUBLISHED
            case FallbackEvaluationScoreStatus.PUBLISHED:
                match next_:
                    case FallbackEvaluationScoreStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackEvaluationScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback evaluation score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_load(self) -> float:
        return round(float(self.grace_days) + self.amount, 2)

    def copy(self) -> FallbackEvaluationScore:
        return FallbackEvaluationScore(
            code=self.code,
            name=self.name,
            amount=self.amount,
            grace_days=self.grace_days,
            pinned=self.pinned,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_fallback_evaluation_score(code: str, name: str) -> FallbackEvaluationScore:
    """Starts a fallback evaluation score in status created."""
    return FallbackEvaluationScore(
        code=code,
        name=name,
        amount=0.0,
        grace_days=0,
        pinned=False,
        segment="",
        status=FallbackEvaluationScoreStatus.CREATED,
    )


class FallbackEvaluationScoreStore(Protocol):
    """Keeps fallback evaluation scores by code."""

    def find(self, code: str) -> FallbackEvaluationScore | None: ...

    def save(self, item: FallbackEvaluationScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackEvaluationScore]: ...


@dataclass
class MemoryFallbackEvaluationScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackEvaluationScore]
    order: list[str]

    def find(self, code: str) -> FallbackEvaluationScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackEvaluationScore) -> None:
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

    def list(self) -> list[FallbackEvaluationScore]:
        out: list[FallbackEvaluationScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_evaluation_score_store() -> FallbackEvaluationScoreStore:
    return MemoryFallbackEvaluationScoreStore(items={}, order=[])


@dataclass
class CachedFallbackEvaluationScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackEvaluationScoreStore
    entries: dict[str, FallbackEvaluationScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackEvaluationScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackEvaluationScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackEvaluationScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackEvaluationScore]:
        return self.inner.list()


def new_cached_fallback_evaluation_score_store(
    inner: MemoryFallbackEvaluationScoreStore,
    ttl: int,
    clock: Clock,
) -> FallbackEvaluationScoreStore:
    return CachedFallbackEvaluationScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackEvaluationScoreQuery:
    """Selects fallback evaluation scores. Empty fields match all."""

    segment: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackEvaluationScore) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackEvaluationScore]) -> list[FallbackEvaluationScore]:
        matched: list[FallbackEvaluationScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_evaluation_scores(
    store: FallbackEvaluationScoreStore,
    query: FallbackEvaluationScoreQuery,
) -> list[FallbackEvaluationScore]:
    return query.apply(store.list())


@dataclass
class FallbackEvaluationScoreView:
    """How screens and exports show a fallback evaluation score."""

    code: str
    name: str
    amount: str
    grace_days: str
    pinned_text: str
    segment_text: str
    status_label: str


def to_fallback_evaluation_score_view(item: FallbackEvaluationScore) -> FallbackEvaluationScoreView:
    return FallbackEvaluationScoreView(
        code=item.code,
        name=truncate(item.name, 80),
        amount=format(item.amount, ".2f"),
        grace_days=str(item.grace_days),
        pinned_text=f"{item.pinned}",
        segment_text=truncate(item.segment, 64),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_evaluation_score_views(items: list[FallbackEvaluationScore]) -> list[FallbackEvaluationScoreView]:
    views: list[FallbackEvaluationScoreView] = []
    for item in items:
        views.append(to_fallback_evaluation_score_view(item))
    return views


def sum_fallback_evaluation_score_view(view: FallbackEvaluationScoreView) -> float:
    parsed_amount = float(view.amount)
    parsed_grace_days = int(view.grace_days)
    return parsed_amount + float(parsed_grace_days)


def normalize_fallback_evaluation_score_code(code: str) -> str:
    """Puts a fallback evaluation score code in its canonical FES- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FES-"):
        return clean
    return f"FES-{clean.replace(' ', '-')}"


def fallback_evaluation_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
