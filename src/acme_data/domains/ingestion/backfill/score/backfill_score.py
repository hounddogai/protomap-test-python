"""Backfill scores: the record, its stores, views, reports, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.exception.global_mapping_exception import GlobalMappingException
from acme_data.domains.ingestion.mapping.exception.mapping_score import normalize_mapping_score_code
from acme_data.domains.ingestion.throttle.throttle_quota.manual_throttle_quota import (
    ManualThrottleQuota,
    manual_throttle_quota_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BackfillScoreStatus(StrEnum):
    """Where a backfill score is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class BackfillScore:
    """A backfill score as the backfill team keeps it."""

    code: str
    title: str
    duration_minutes: int
    segment: str
    null_ratio: float
    status: BackfillScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillScoreStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: BackfillScoreStatus) -> bool:
        match self.status:
            case BackfillScoreStatus.REQUESTED:
                match next_:
                    case BackfillScoreStatus.GRANTED | BackfillScoreStatus.EXPIRED:
                        return True
                return False
            case BackfillScoreStatus.GRANTED:
                match next_:
                    case BackfillScoreStatus.REVOKED | BackfillScoreStatus.EXPIRED:
                        return True
                return False
            case BackfillScoreStatus.REVOKED:
                return next_ == BackfillScoreStatus.EXPIRED
        return False

    def move_to(self, next_: BackfillScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'backfill score'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(self.null_ratio * float(self.duration_minutes), 2)

    def copy(self) -> BackfillScore:
        return BackfillScore(
            code=self.code,
            title=self.title,
            duration_minutes=self.duration_minutes,
            segment=self.segment,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_backfill_score(code: str, title: str) -> BackfillScore:
    """Starts a backfill score in status requested."""
    return BackfillScore(
        code=code,
        title=title,
        duration_minutes=0,
        segment="",
        null_ratio=0.0,
        status=BackfillScoreStatus.REQUESTED,
    )


class BackfillScoreStore(Protocol):
    """Keeps backfill scores by code."""

    def find(self, code: str) -> BackfillScore | None: ...

    def save(self, item: BackfillScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BackfillScore]: ...


@dataclass
class MemoryBackfillScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BackfillScore]
    order: list[str]

    def find(self, code: str) -> BackfillScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BackfillScore) -> None:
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

    def list(self) -> list[BackfillScore]:
        out: list[BackfillScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_backfill_score_store() -> BackfillScoreStore:
    return MemoryBackfillScoreStore(items={}, order=[])


@dataclass
class CachedBackfillScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBackfillScoreStore
    entries: dict[str, BackfillScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BackfillScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BackfillScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BackfillScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BackfillScore]:
        return self.inner.list()


def new_cached_backfill_score_store(inner: MemoryBackfillScoreStore, ttl: int, clock: Clock) -> BackfillScoreStore:
    return CachedBackfillScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BackfillScoreQuery:
    """Selects backfill scores. Empty fields match all."""

    segment: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: BackfillScore) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BackfillScore]) -> list[BackfillScore]:
        matched: list[BackfillScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_backfill_scores(store: BackfillScoreStore, query: BackfillScoreQuery) -> list[BackfillScore]:
    return query.apply(store.list())


@dataclass
class BackfillScoreView:
    """How screens and exports show a backfill score."""

    code: str
    title: str
    duration_minutes_text: str
    segment: str
    null_ratio: str
    status_label: str


def to_backfill_score_view(item: BackfillScore) -> BackfillScoreView:
    return BackfillScoreView(
        code=truncate(item.code, 64),
        title=item.title,
        duration_minutes_text=str(item.duration_minutes),
        segment=item.segment,
        null_ratio=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_backfill_score_views(items: list[BackfillScore]) -> list[BackfillScoreView]:
    views: list[BackfillScoreView] = []
    for item in items:
        views.append(to_backfill_score_view(item))
    return views


def sum_backfill_score_view(view: BackfillScoreView) -> float:
    parsed_duration_minutes = int(view.duration_minutes_text)
    parsed_null_ratio = float(view.null_ratio)
    return float(parsed_duration_minutes) + parsed_null_ratio


@dataclass
class BackfillScoreReport:
    """Totals of backfill scores by segment."""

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


def build_backfill_score_report(title: str, items: list[BackfillScore], clock: Clock) -> BackfillScoreReport:
    groups: dict[str, list[BackfillScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BackfillScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return BackfillScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_backfill_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def backfill_score_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_global_mapping_exceptions_for_score(items: list[GlobalMappingException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_backfill_scores_from_exception(items: list[GlobalMappingException]) -> list[BackfillScore]:
    out: list[BackfillScore] = []
    for item in items:
        derived = new_backfill_score(item.code + "-plan", item.label())
        out.append(derived)
    return out


def assign_backfill_score(item: BackfillScore) -> str:
    return normalize_mapping_score_code(item.code)


def summarize_manual_throttle_quotas_for_score(items: list[ManualThrottleQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_backfill_scores_from_quota(items: list[ManualThrottleQuota]) -> list[BackfillScore]:
    out: list[BackfillScore] = []
    for item in items:
        derived = new_backfill_score(item.code + "-draft", item.label())
        out.append(derived)
    return out


def merge_backfill_score(item: BackfillScore) -> str:
    return manual_throttle_quota_bucket(item.weighted_exposure())
