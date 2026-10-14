"""Fallback tag policy targets: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackTagPolicyTargetStatus(StrEnum):
    """Where a fallback tag policy target is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class FallbackTagPolicyTarget:
    """One fallback tag policy target, with what the planners need to act on it."""

    code: str
    title: str
    batch_size: int
    notes: str
    discount: float
    version: int
    limit: int
    freshness_hours: int
    segment: str
    country: str
    locale: str
    status: FallbackTagPolicyTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackTagPolicyTargetStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: FallbackTagPolicyTargetStatus) -> bool:
        match self.status:
            case FallbackTagPolicyTargetStatus.IDLE:
                match next_:
                    case FallbackTagPolicyTargetStatus.WARMING | FallbackTagPolicyTargetStatus.DRAINING:
                        return True
                return False
            case FallbackTagPolicyTargetStatus.WARMING:
                match next_:
                    case FallbackTagPolicyTargetStatus.READY | FallbackTagPolicyTargetStatus.STOPPED:
                        return True
                return False
            case FallbackTagPolicyTargetStatus.READY:
                return next_ == FallbackTagPolicyTargetStatus.DRAINING or next_ == FallbackTagPolicyTargetStatus.STOPPED
            case FallbackTagPolicyTargetStatus.DRAINING:
                return next_ == FallbackTagPolicyTargetStatus.STOPPED
        return False

    def move_to(self, next_: FallbackTagPolicyTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback tag policy target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_load(self) -> float:
        return round(float(self.version) + float(self.freshness_hours), 2)

    def copy(self) -> FallbackTagPolicyTarget:
        return FallbackTagPolicyTarget(
            code=self.code,
            title=self.title,
            batch_size=self.batch_size,
            notes=self.notes,
            discount=self.discount,
            version=self.version,
            limit=self.limit,
            freshness_hours=self.freshness_hours,
            segment=self.segment,
            country=self.country,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_fallback_tag_policy_target(code: str, title: str) -> FallbackTagPolicyTarget:
    """Starts a fallback tag policy target in status idle."""
    return FallbackTagPolicyTarget(
        code=code,
        title=title,
        batch_size=0,
        notes="",
        discount=0.0,
        version=0,
        limit=0,
        freshness_hours=0,
        segment="",
        country="",
        locale="",
        status=FallbackTagPolicyTargetStatus.IDLE,
    )


class FallbackTagPolicyTargetStore(Protocol):
    """Keeps fallback tag policy targets by code."""

    def find(self, code: str) -> FallbackTagPolicyTarget | None: ...

    def save(self, item: FallbackTagPolicyTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackTagPolicyTarget]: ...


@dataclass
class MemoryFallbackTagPolicyTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackTagPolicyTarget]
    order: list[str]

    def find(self, code: str) -> FallbackTagPolicyTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackTagPolicyTarget) -> None:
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

    def list(self) -> list[FallbackTagPolicyTarget]:
        out: list[FallbackTagPolicyTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_tag_policy_target_store() -> FallbackTagPolicyTargetStore:
    return MemoryFallbackTagPolicyTargetStore(items={}, order=[])


@dataclass
class CachedFallbackTagPolicyTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackTagPolicyTargetStore
    entries: dict[str, FallbackTagPolicyTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackTagPolicyTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackTagPolicyTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackTagPolicyTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackTagPolicyTarget]:
        return self.inner.list()


def new_cached_fallback_tag_policy_target_store(
    inner: MemoryFallbackTagPolicyTargetStore,
    ttl: int,
    clock: Clock,
) -> FallbackTagPolicyTargetStore:
    return CachedFallbackTagPolicyTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackTagPolicyTargetQuery:
    """Selects fallback tag policy targets. Empty fields match all."""

    segment: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackTagPolicyTarget) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackTagPolicyTarget]) -> list[FallbackTagPolicyTarget]:
        matched: list[FallbackTagPolicyTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_tag_policy_targets(
    store: FallbackTagPolicyTargetStore,
    query: FallbackTagPolicyTargetQuery,
) -> list[FallbackTagPolicyTarget]:
    return query.apply(store.list())


@dataclass
class FallbackTagPolicyTargetView:
    """How screens and exports show a fallback tag policy target."""

    code_text: str
    title: str
    batch_size: str
    notes_text: str
    discount: str
    version: str
    limit_text: str
    freshness_hours: str
    segment: str
    country: str
    locale: str
    status_label: str


def to_fallback_tag_policy_target_view(item: FallbackTagPolicyTarget) -> FallbackTagPolicyTargetView:
    return FallbackTagPolicyTargetView(
        code_text=item.code,
        title=item.title,
        batch_size=str(item.batch_size),
        notes_text=truncate(item.notes, 80),
        discount=format(item.discount, ".2f"),
        version=str(item.version),
        limit_text=str(item.limit),
        freshness_hours=str(item.freshness_hours),
        segment=item.segment,
        country=item.country,
        locale=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_tag_policy_target_views(items: list[FallbackTagPolicyTarget]) -> list[FallbackTagPolicyTargetView]:
    views: list[FallbackTagPolicyTargetView] = []
    for item in items:
        views.append(to_fallback_tag_policy_target_view(item))
    return views


def sum_fallback_tag_policy_target_view(view: FallbackTagPolicyTargetView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_discount = float(view.discount)
    parsed_version = int(view.version)
    return float(parsed_batch_size) + parsed_discount + float(parsed_version)


@dataclass
class FallbackTagPolicyTargetReport:
    """Totals of fallback tag policy targets by segment."""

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


def build_fallback_tag_policy_target_report(
    title: str,
    items: list[FallbackTagPolicyTarget],
    clock: Clock,
) -> FallbackTagPolicyTargetReport:
    groups: dict[str, list[FallbackTagPolicyTarget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackTagPolicyTarget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return FallbackTagPolicyTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def fallback_tag_policy_target_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_fallback_tag_policy_target(score: float) -> str:
    """Names the band a fallback tag policy target score falls in."""
    if score < 24.3:
        return "low"
    if score < 34.6:
        return "ok"
    if score < 55.5:
        return "minimal"
    return "high"
