"""Fallback analysis digests: the record, its stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackAnalysisDigestStatus(StrEnum):
    """Where a fallback analysis digest is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackAnalysisDigest:
    """One fallback analysis digest, with what the planners need to act on it."""

    code: str
    title: str
    phone: str
    job_id: str
    score: float
    minimum: float
    status: FallbackAnalysisDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackAnalysisDigestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackAnalysisDigestStatus) -> bool:
        match self.status:
            case FallbackAnalysisDigestStatus.CREATED:
                match next_:
                    case FallbackAnalysisDigestStatus.PUBLISHED:
                        return True
                return False
            case FallbackAnalysisDigestStatus.VALIDATED:
                return next_ == FallbackAnalysisDigestStatus.PUBLISHED or next_ == FallbackAnalysisDigestStatus.RETIRED
            case FallbackAnalysisDigestStatus.PUBLISHED:
                return next_ == FallbackAnalysisDigestStatus.RETIRED
        return False

    def move_to(self, next_: FallbackAnalysisDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback analysis digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_load(self) -> float:
        return round(self.minimum + self.score, 2)

    def copy(self) -> FallbackAnalysisDigest:
        return FallbackAnalysisDigest(
            code=self.code,
            title=self.title,
            phone=self.phone,
            job_id=self.job_id,
            score=self.score,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_analysis_digest(code: str, title: str) -> FallbackAnalysisDigest:
    """Starts a fallback analysis digest in status created."""
    return FallbackAnalysisDigest(
        code=code,
        title=title,
        phone="",
        job_id="",
        score=0.0,
        minimum=0.0,
        status=FallbackAnalysisDigestStatus.CREATED,
    )


class FallbackAnalysisDigestStore(Protocol):
    """Keeps fallback analysis digests by code."""

    def find(self, code: str) -> FallbackAnalysisDigest | None: ...

    def save(self, item: FallbackAnalysisDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackAnalysisDigest]: ...


@dataclass
class MemoryFallbackAnalysisDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackAnalysisDigest]
    order: list[str]

    def find(self, code: str) -> FallbackAnalysisDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackAnalysisDigest) -> None:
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

    def list(self) -> list[FallbackAnalysisDigest]:
        out: list[FallbackAnalysisDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_analysis_digest_store() -> FallbackAnalysisDigestStore:
    return MemoryFallbackAnalysisDigestStore(items={}, order=[])


@dataclass
class CachedFallbackAnalysisDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackAnalysisDigestStore
    entries: dict[str, FallbackAnalysisDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackAnalysisDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackAnalysisDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackAnalysisDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackAnalysisDigest]:
        return self.inner.list()


def new_cached_fallback_analysis_digest_store(
    inner: MemoryFallbackAnalysisDigestStore,
    ttl: int,
    clock: Clock,
) -> FallbackAnalysisDigestStore:
    return CachedFallbackAnalysisDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackAnalysisDigestQuery:
    """Selects fallback analysis digests. Empty fields match all."""

    title: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackAnalysisDigest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackAnalysisDigest]) -> list[FallbackAnalysisDigest]:
        matched: list[FallbackAnalysisDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_analysis_digests(
    store: FallbackAnalysisDigestStore,
    query: FallbackAnalysisDigestQuery,
) -> list[FallbackAnalysisDigest]:
    return query.apply(store.list())


@dataclass
class FallbackAnalysisDigestReport:
    """Totals of fallback analysis digests by title."""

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


def build_fallback_analysis_digest_report(
    title: str,
    items: list[FallbackAnalysisDigest],
    clock: Clock,
) -> FallbackAnalysisDigestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return FallbackAnalysisDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_fallback_analysis_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_analysis_digest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def classify_fallback_analysis_digest(score: float) -> str:
    """Names the band a fallback analysis digest score falls in."""
    if score < 57.9:
        return "critical"
    if score < 87.0:
        return "ok"
    return "low"
