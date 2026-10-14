"""Rolling access request groups: the record, its stores, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.request_proposal.access_request_mapping import AccessRequestMapping
from acme_data.domains.governance.access_request.request_proposal.adaptive_access_request_proposal import (
    adaptive_access_request_proposal_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RollingAccessRequestGroupStatus(StrEnum):
    """Where a rolling access request group is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollingAccessRequestGroup:
    """A rolling access request group. Its code is unique within a tenant."""

    code: str
    label: str
    grace_days: int
    accuracy: float
    freshness_hours: int
    sequence: int
    retries: int
    revision: int
    reviewer: str
    region: str
    status: RollingAccessRequestGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingAccessRequestGroupStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollingAccessRequestGroupStatus) -> bool:
        match self.status:
            case RollingAccessRequestGroupStatus.PROPOSED:
                return next_ == RollingAccessRequestGroupStatus.REJECTED or next_ == RollingAccessRequestGroupStatus.WITHDRAWN
            case RollingAccessRequestGroupStatus.APPROVED:
                return next_ == RollingAccessRequestGroupStatus.WITHDRAWN
            case RollingAccessRequestGroupStatus.REJECTED:
                return next_ == RollingAccessRequestGroupStatus.WITHDRAWN
        return False

    def move_to(self, next_: RollingAccessRequestGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling access request group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_volume(self) -> float:
        return round(float(self.revision) + float(self.sequence), 2)

    def copy(self) -> RollingAccessRequestGroup:
        return RollingAccessRequestGroup(
            code=self.code,
            label=self.label,
            grace_days=self.grace_days,
            accuracy=self.accuracy,
            freshness_hours=self.freshness_hours,
            sequence=self.sequence,
            retries=self.retries,
            revision=self.revision,
            reviewer=self.reviewer,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_rolling_access_request_group(code: str, label: str) -> RollingAccessRequestGroup:
    """Starts a rolling access request group in status proposed."""
    return RollingAccessRequestGroup(
        code=code,
        label=label,
        grace_days=0,
        accuracy=0.0,
        freshness_hours=0,
        sequence=0,
        retries=0,
        revision=0,
        reviewer="",
        region="",
        status=RollingAccessRequestGroupStatus.PROPOSED,
    )


class RollingAccessRequestGroupStore(Protocol):
    """Keeps rolling access request groups by code."""

    def find(self, code: str) -> RollingAccessRequestGroup | None: ...

    def save(self, item: RollingAccessRequestGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingAccessRequestGroup]: ...


@dataclass
class MemoryRollingAccessRequestGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingAccessRequestGroup]
    order: list[str]

    def find(self, code: str) -> RollingAccessRequestGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingAccessRequestGroup) -> None:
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

    def list(self) -> list[RollingAccessRequestGroup]:
        out: list[RollingAccessRequestGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_access_request_group_store() -> RollingAccessRequestGroupStore:
    return MemoryRollingAccessRequestGroupStore(items={}, order=[])


@dataclass
class CachedRollingAccessRequestGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingAccessRequestGroupStore
    entries: dict[str, RollingAccessRequestGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingAccessRequestGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingAccessRequestGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingAccessRequestGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingAccessRequestGroup]:
        return self.inner.list()


def new_cached_rolling_access_request_group_store(
    inner: MemoryRollingAccessRequestGroupStore,
    ttl: int,
    clock: Clock,
) -> RollingAccessRequestGroupStore:
    return CachedRollingAccessRequestGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingAccessRequestGroupQuery:
    """Selects rolling access request groups. Empty fields match all."""

    region: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingAccessRequestGroup) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingAccessRequestGroup]) -> list[RollingAccessRequestGroup]:
        matched: list[RollingAccessRequestGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_access_request_groups(
    store: RollingAccessRequestGroupStore,
    query: RollingAccessRequestGroupQuery,
) -> list[RollingAccessRequestGroup]:
    return query.apply(store.list())


@dataclass
class RollingAccessRequestGroupView:
    """How screens and exports show a rolling access request group."""

    code: str
    label_text: str
    grace_days: str
    accuracy: str
    freshness_hours: str
    sequence: str
    retries: str
    revision_text: str
    reviewer: str
    region_text: str
    status_label: str


def to_rolling_access_request_group_view(item: RollingAccessRequestGroup) -> RollingAccessRequestGroupView:
    return RollingAccessRequestGroupView(
        code=item.code,
        label_text=item.label,
        grace_days=str(item.grace_days),
        accuracy=format(item.accuracy, ".2f"),
        freshness_hours=str(item.freshness_hours),
        sequence=str(item.sequence),
        retries=str(item.retries),
        revision_text=str(item.revision),
        reviewer=item.reviewer,
        region_text=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_access_request_group_views(
    items: list[RollingAccessRequestGroup],
) -> list[RollingAccessRequestGroupView]:
    views: list[RollingAccessRequestGroupView] = []
    for item in items:
        views.append(to_rolling_access_request_group_view(item))
    return views


def sum_rolling_access_request_group_view(view: RollingAccessRequestGroupView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_accuracy = float(view.accuracy)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_grace_days) + parsed_accuracy + float(parsed_freshness_hours)


def classify_rolling_access_request_group(score: float) -> str:
    """Names the band a rolling access request group score falls in."""
    if score < 8.5:
        return "minimal"
    if score < 16.7:
        return "low"
    if score < 78.5:
        return "high"
    return "watch"


def rolling_access_request_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def probe_rolling_access_request_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-access-request-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_access_request_mappings_for_group(items: list[AccessRequestMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_rolling_access_request_groups_from_mapping(
    items: list[AccessRequestMapping],
) -> list[RollingAccessRequestGroup]:
    out: list[RollingAccessRequestGroup] = []
    for item in items:
        derived = new_rolling_access_request_group(item.code + "-plan", item.label())
        out.append(derived)
    return out


def score_rolling_access_request_group(item: RollingAccessRequestGroup) -> str:
    return adaptive_access_request_proposal_bucket(item.effective_volume())
