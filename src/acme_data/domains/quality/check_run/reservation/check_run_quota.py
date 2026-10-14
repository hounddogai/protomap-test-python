"""Check run quotas: the record, its stores, reports, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.strict_profile_item.adaptive_profile_item import (
    AdaptiveProfileItem,
    adaptive_profile_item_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CheckRunQuotaStatus(StrEnum):
    """Where a check run quota is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CheckRunQuota:
    """A check run quota as the check run team keeps it."""

    code: str
    title: str
    column: str
    maximum: float
    drift: float
    updated_at: int
    bytes_scanned: int
    feature_name: str
    owner_team: str
    status: CheckRunQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunQuotaStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CheckRunQuotaStatus) -> bool:
        match self.status:
            case CheckRunQuotaStatus.PROPOSED:
                match next_:
                    case CheckRunQuotaStatus.APPROVED:
                        return True
                return False
            case CheckRunQuotaStatus.APPROVED:
                return next_ == CheckRunQuotaStatus.REJECTED or next_ == CheckRunQuotaStatus.WITHDRAWN
            case CheckRunQuotaStatus.REJECTED:
                match next_:
                    case CheckRunQuotaStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: CheckRunQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_total(self) -> float:
        return round(self.maximum * self.drift, 2)

    def copy(self) -> CheckRunQuota:
        return CheckRunQuota(
            code=self.code,
            title=self.title,
            column=self.column,
            maximum=self.maximum,
            drift=self.drift,
            updated_at=self.updated_at,
            bytes_scanned=self.bytes_scanned,
            feature_name=self.feature_name,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_check_run_quota(code: str, title: str) -> CheckRunQuota:
    """Starts a check run quota in status proposed."""
    return CheckRunQuota(
        code=code,
        title=title,
        column="",
        maximum=0.0,
        drift=0.0,
        updated_at=0,
        bytes_scanned=0,
        feature_name="",
        owner_team="",
        status=CheckRunQuotaStatus.PROPOSED,
    )


class CheckRunQuotaStore(Protocol):
    """Keeps check run quotas by code."""

    def find(self, code: str) -> CheckRunQuota | None: ...

    def save(self, item: CheckRunQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CheckRunQuota]: ...


@dataclass
class MemoryCheckRunQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CheckRunQuota]
    order: list[str]

    def find(self, code: str) -> CheckRunQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CheckRunQuota) -> None:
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

    def list(self) -> list[CheckRunQuota]:
        out: list[CheckRunQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_check_run_quota_store() -> CheckRunQuotaStore:
    return MemoryCheckRunQuotaStore(items={}, order=[])


@dataclass
class CachedCheckRunQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCheckRunQuotaStore
    entries: dict[str, CheckRunQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CheckRunQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CheckRunQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CheckRunQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CheckRunQuota]:
        return self.inner.list()


def new_cached_check_run_quota_store(inner: MemoryCheckRunQuotaStore, ttl: int, clock: Clock) -> CheckRunQuotaStore:
    return CachedCheckRunQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CheckRunQuotaQuery:
    """Selects check run quotas. Empty fields match all."""

    owner_team: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: CheckRunQuota) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CheckRunQuota]) -> list[CheckRunQuota]:
        matched: list[CheckRunQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_check_run_quotas(store: CheckRunQuotaStore, query: CheckRunQuotaQuery) -> list[CheckRunQuota]:
    return query.apply(store.list())


@dataclass
class CheckRunQuotaReport:
    """Totals of check run quotas by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_check_run_quota_report(title: str, items: list[CheckRunQuota], clock: Clock) -> CheckRunQuotaReport:
    groups: dict[str, list[CheckRunQuota]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CheckRunQuota] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return CheckRunQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def check_run_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.94
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def check_run_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def summarize_adaptive_profile_items_for_quota(items: list[AdaptiveProfileItem]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_check_run_quotas_from_item(items: list[AdaptiveProfileItem]) -> list[CheckRunQuota]:
    out: list[CheckRunQuota] = []
    for item in items:
        derived = new_check_run_quota(item.code + "-draft", item.label())
        out.append(derived)
    return out


def derive_check_run_quota(item: CheckRunQuota) -> str:
    return adaptive_profile_item_bucket(item.projected_total())
