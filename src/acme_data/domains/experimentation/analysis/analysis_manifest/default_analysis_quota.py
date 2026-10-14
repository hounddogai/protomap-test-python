"""Default analysis quotas: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultAnalysisQuotaStatus(StrEnum):
    """Where a default analysis quota is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DefaultAnalysisQuota:
    """A default analysis quota. Its code is unique within a tenant."""

    code: str
    label: str
    description: str
    tags: list[str]
    duration_minutes: int
    status: DefaultAnalysisQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultAnalysisQuotaStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DefaultAnalysisQuotaStatus) -> bool:
        match self.status:
            case DefaultAnalysisQuotaStatus.PLANNED:
                return next_ == DefaultAnalysisQuotaStatus.SCHEDULED
            case DefaultAnalysisQuotaStatus.SCHEDULED:
                return next_ == DefaultAnalysisQuotaStatus.COMPLETED or next_ == DefaultAnalysisQuotaStatus.CANCELLED
            case DefaultAnalysisQuotaStatus.IN_PROGRESS:
                return next_ == DefaultAnalysisQuotaStatus.COMPLETED or next_ == DefaultAnalysisQuotaStatus.CANCELLED
            case DefaultAnalysisQuotaStatus.COMPLETED:
                match next_:
                    case DefaultAnalysisQuotaStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultAnalysisQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default analysis quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.duration_minutes)

    def copy(self) -> DefaultAnalysisQuota:
        return DefaultAnalysisQuota(
            code=self.code,
            label=self.label,
            description=self.description,
            tags=self.tags,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_analysis_quota(code: str, label: str) -> DefaultAnalysisQuota:
    """Starts a default analysis quota in status planned."""
    return DefaultAnalysisQuota(
        code=code,
        label=label,
        description="",
        tags=[],
        duration_minutes=0,
        status=DefaultAnalysisQuotaStatus.PLANNED,
    )


class DefaultAnalysisQuotaStore(Protocol):
    """Keeps default analysis quotas by code."""

    def find(self, code: str) -> DefaultAnalysisQuota | None: ...

    def save(self, item: DefaultAnalysisQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultAnalysisQuota]: ...


@dataclass
class MemoryDefaultAnalysisQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultAnalysisQuota]
    order: list[str]

    def find(self, code: str) -> DefaultAnalysisQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultAnalysisQuota) -> None:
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

    def list(self) -> list[DefaultAnalysisQuota]:
        out: list[DefaultAnalysisQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_analysis_quota_store() -> DefaultAnalysisQuotaStore:
    return MemoryDefaultAnalysisQuotaStore(items={}, order=[])


@dataclass
class CachedDefaultAnalysisQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultAnalysisQuotaStore
    entries: dict[str, DefaultAnalysisQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultAnalysisQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultAnalysisQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultAnalysisQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultAnalysisQuota]:
        return self.inner.list()


def new_cached_default_analysis_quota_store(
    inner: MemoryDefaultAnalysisQuotaStore,
    ttl: int,
    clock: Clock,
) -> DefaultAnalysisQuotaStore:
    return CachedDefaultAnalysisQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultAnalysisQuotaQuery:
    """Selects default analysis quotas. Empty fields match all."""

    label: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultAnalysisQuota) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultAnalysisQuota]) -> list[DefaultAnalysisQuota]:
        matched: list[DefaultAnalysisQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_analysis_quotas(
    store: DefaultAnalysisQuotaStore,
    query: DefaultAnalysisQuotaQuery,
) -> list[DefaultAnalysisQuota]:
    return query.apply(store.list())


@dataclass
class DefaultAnalysisQuotaView:
    """How screens and exports show a default analysis quota."""

    code: str
    label: str
    description: str
    duration_minutes: str
    status_label: str


def to_default_analysis_quota_view(item: DefaultAnalysisQuota) -> DefaultAnalysisQuotaView:
    return DefaultAnalysisQuotaView(
        code=truncate(item.code, 120),
        label=item.label,
        description=truncate(item.description, 64),
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_default_analysis_quota_views(items: list[DefaultAnalysisQuota]) -> list[DefaultAnalysisQuotaView]:
    views: list[DefaultAnalysisQuotaView] = []
    for item in items:
        views.append(to_default_analysis_quota_view(item))
    return views


def sum_default_analysis_quota_view(view: DefaultAnalysisQuotaView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_duration_minutes)


@dataclass
class DefaultAnalysisQuotaReport:
    """Totals of default analysis quotas by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_default_analysis_quota_report(
    title: str,
    items: list[DefaultAnalysisQuota],
    clock: Clock,
) -> DefaultAnalysisQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return DefaultAnalysisQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_default_analysis_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-analysis-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def default_analysis_quota_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def default_analysis_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 15979.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 15979.0:
            break
        spent += amount
        accepted += 1
    return accepted
