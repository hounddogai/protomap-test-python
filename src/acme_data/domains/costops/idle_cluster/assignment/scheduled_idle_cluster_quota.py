"""Scheduled idle cluster quotas: the record, its stores, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.slot.budget_preference import BudgetPreference, budget_preference_bucket
from acme_data.domains.costops.chargeback.tier.chargeback_milestone import chargeback_milestone_bucket
from acme_data.domains.costops.chargeback.tier.manual_chargeback_reservation import ManualChargebackReservation
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledIdleClusterQuotaStatus(StrEnum):
    """Where a scheduled idle cluster quota is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledIdleClusterQuota:
    """The record of a scheduled idle cluster quota and its current status."""

    code: str
    label: str
    timezone: str
    discount: float
    created_at: int
    owner_id: str
    job_id: str
    sample_rate: float
    title: str
    watermark: int
    pinned: bool
    status: ScheduledIdleClusterQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledIdleClusterQuotaStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledIdleClusterQuotaStatus) -> bool:
        match self.status:
            case ScheduledIdleClusterQuotaStatus.REQUESTED:
                match next_:
                    case ScheduledIdleClusterQuotaStatus.GRANTED | ScheduledIdleClusterQuotaStatus.EXPIRED:
                        return True
                return False
            case ScheduledIdleClusterQuotaStatus.GRANTED:
                match next_:
                    case ScheduledIdleClusterQuotaStatus.REVOKED | ScheduledIdleClusterQuotaStatus.EXPIRED:
                        return True
                return False
            case ScheduledIdleClusterQuotaStatus.REVOKED:
                return next_ == ScheduledIdleClusterQuotaStatus.EXPIRED
        return False

    def move_to(self, next_: ScheduledIdleClusterQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled idle cluster quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_load(self) -> float:
        return round(self.discount + float(self.created_at), 2)

    def copy(self) -> ScheduledIdleClusterQuota:
        return ScheduledIdleClusterQuota(
            code=self.code,
            label=self.label,
            timezone=self.timezone,
            discount=self.discount,
            created_at=self.created_at,
            owner_id=self.owner_id,
            job_id=self.job_id,
            sample_rate=self.sample_rate,
            title=self.title,
            watermark=self.watermark,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_idle_cluster_quota(code: str, label: str) -> ScheduledIdleClusterQuota:
    """Starts a scheduled idle cluster quota in status requested."""
    return ScheduledIdleClusterQuota(
        code=code,
        label=label,
        timezone="",
        discount=0.0,
        created_at=0,
        owner_id="",
        job_id="",
        sample_rate=0.0,
        title="",
        watermark=0,
        pinned=False,
        status=ScheduledIdleClusterQuotaStatus.REQUESTED,
    )


class ScheduledIdleClusterQuotaStore(Protocol):
    """Keeps scheduled idle cluster quotas by code."""

    def find(self, code: str) -> ScheduledIdleClusterQuota | None: ...

    def save(self, item: ScheduledIdleClusterQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledIdleClusterQuota]: ...


@dataclass
class MemoryScheduledIdleClusterQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledIdleClusterQuota]
    order: list[str]

    def find(self, code: str) -> ScheduledIdleClusterQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledIdleClusterQuota) -> None:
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

    def list(self) -> list[ScheduledIdleClusterQuota]:
        out: list[ScheduledIdleClusterQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_idle_cluster_quota_store() -> ScheduledIdleClusterQuotaStore:
    return MemoryScheduledIdleClusterQuotaStore(items={}, order=[])


@dataclass
class CachedScheduledIdleClusterQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledIdleClusterQuotaStore
    entries: dict[str, ScheduledIdleClusterQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledIdleClusterQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledIdleClusterQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledIdleClusterQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledIdleClusterQuota]:
        return self.inner.list()


def new_cached_scheduled_idle_cluster_quota_store(
    inner: MemoryScheduledIdleClusterQuotaStore,
    ttl: int,
    clock: Clock,
) -> ScheduledIdleClusterQuotaStore:
    return CachedScheduledIdleClusterQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledIdleClusterQuotaQuery:
    """Selects scheduled idle cluster quotas. Empty fields match all."""

    label: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledIdleClusterQuota) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledIdleClusterQuota]) -> list[ScheduledIdleClusterQuota]:
        matched: list[ScheduledIdleClusterQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_idle_cluster_quotas(
    store: ScheduledIdleClusterQuotaStore,
    query: ScheduledIdleClusterQuotaQuery,
) -> list[ScheduledIdleClusterQuota]:
    return query.apply(store.list())


@dataclass
class ScheduledIdleClusterQuotaReport:
    """Totals of scheduled idle cluster quotas by label."""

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


def build_scheduled_idle_cluster_quota_report(
    title: str,
    items: list[ScheduledIdleClusterQuota],
    clock: Clock,
) -> ScheduledIdleClusterQuotaReport:
    groups: dict[str, list[ScheduledIdleClusterQuota]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledIdleClusterQuota] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return ScheduledIdleClusterQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_scheduled_idle_cluster_quota(score: float) -> str:
    """Names the band a scheduled idle cluster quota score falls in."""
    if score < 23.8:
        return "watch"
    if score < 43.2:
        return "high"
    if score < 66.2:
        return "elevated"
    return "low"


def scheduled_idle_cluster_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 48937.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 48937.0:
            break
        spent += amount
        accepted += 1
    return accepted


def scheduled_idle_cluster_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.59
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_budget_preferences_for_quota(items: list[BudgetPreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_scheduled_idle_cluster_quotas_from_preference(
    items: list[BudgetPreference],
) -> list[ScheduledIdleClusterQuota]:
    out: list[ScheduledIdleClusterQuota] = []
    for item in items:
        derived = new_scheduled_idle_cluster_quota(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def split_scheduled_idle_cluster_quota(item: ScheduledIdleClusterQuota) -> str:
    return budget_preference_bucket(item.effective_load())


def summarize_manual_chargeback_reservations_for_quota(
    items: list[ManualChargebackReservation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_scheduled_idle_cluster_quotas_from_reservation(
    items: list[ManualChargebackReservation],
) -> list[ScheduledIdleClusterQuota]:
    out: list[ScheduledIdleClusterQuota] = []
    for item in items:
        derived = new_scheduled_idle_cluster_quota(item.code + "-next", item.label())
        out.append(derived)
    return out


def merge_scheduled_idle_cluster_quota(item: ScheduledIdleClusterQuota) -> str:
    return chargeback_milestone_bucket(item.effective_load())
