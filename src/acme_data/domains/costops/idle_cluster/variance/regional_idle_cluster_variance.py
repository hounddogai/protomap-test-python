"""Regional idle cluster variances: the record, its stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RegionalIdleClusterVarianceStatus(StrEnum):
    """Where a regional idle cluster variance is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RegionalIdleClusterVariance:
    """A regional idle cluster variance. Its code is unique within a tenant."""

    code: str
    title: str
    duration_minutes: int
    currency: str
    active: bool
    segment: str
    dataset_id: str
    discount: float
    floor_value: float
    status: RegionalIdleClusterVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalIdleClusterVarianceStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RegionalIdleClusterVarianceStatus) -> bool:
        match self.status:
            case RegionalIdleClusterVarianceStatus.PROPOSED:
                match next_:
                    case RegionalIdleClusterVarianceStatus.REJECTED | RegionalIdleClusterVarianceStatus.WITHDRAWN:
                        return True
                return False
            case RegionalIdleClusterVarianceStatus.APPROVED:
                match next_:
                    case RegionalIdleClusterVarianceStatus.WITHDRAWN:
                        return True
                return False
            case RegionalIdleClusterVarianceStatus.REJECTED:
                match next_:
                    case RegionalIdleClusterVarianceStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalIdleClusterVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional idle cluster variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_exposure(self) -> float:
        return round(self.floor_value * float(self.duration_minutes), 2)

    def copy(self) -> RegionalIdleClusterVariance:
        return RegionalIdleClusterVariance(
            code=self.code,
            title=self.title,
            duration_minutes=self.duration_minutes,
            currency=self.currency,
            active=self.active,
            segment=self.segment,
            dataset_id=self.dataset_id,
            discount=self.discount,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_regional_idle_cluster_variance(code: str, title: str) -> RegionalIdleClusterVariance:
    """Starts a regional idle cluster variance in status proposed."""
    return RegionalIdleClusterVariance(
        code=code,
        title=title,
        duration_minutes=0,
        currency="",
        active=False,
        segment="",
        dataset_id="",
        discount=0.0,
        floor_value=0.0,
        status=RegionalIdleClusterVarianceStatus.PROPOSED,
    )


class RegionalIdleClusterVarianceStore(Protocol):
    """Keeps regional idle cluster variances by code."""

    def find(self, code: str) -> RegionalIdleClusterVariance | None: ...

    def save(self, item: RegionalIdleClusterVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalIdleClusterVariance]: ...


@dataclass
class MemoryRegionalIdleClusterVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalIdleClusterVariance]
    order: list[str]

    def find(self, code: str) -> RegionalIdleClusterVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalIdleClusterVariance) -> None:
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

    def list(self) -> list[RegionalIdleClusterVariance]:
        out: list[RegionalIdleClusterVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_idle_cluster_variance_store() -> RegionalIdleClusterVarianceStore:
    return MemoryRegionalIdleClusterVarianceStore(items={}, order=[])


@dataclass
class CachedRegionalIdleClusterVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalIdleClusterVarianceStore
    entries: dict[str, RegionalIdleClusterVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalIdleClusterVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalIdleClusterVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalIdleClusterVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalIdleClusterVariance]:
        return self.inner.list()


def new_cached_regional_idle_cluster_variance_store(
    inner: MemoryRegionalIdleClusterVarianceStore,
    ttl: int,
    clock: Clock,
) -> RegionalIdleClusterVarianceStore:
    return CachedRegionalIdleClusterVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalIdleClusterVarianceQuery:
    """Selects regional idle cluster variances. Empty fields match all."""

    segment: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalIdleClusterVariance) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalIdleClusterVariance]) -> list[RegionalIdleClusterVariance]:
        matched: list[RegionalIdleClusterVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_idle_cluster_variances(
    store: RegionalIdleClusterVarianceStore,
    query: RegionalIdleClusterVarianceQuery,
) -> list[RegionalIdleClusterVariance]:
    return query.apply(store.list())


@dataclass
class RegionalIdleClusterVarianceView:
    """How screens and exports show a regional idle cluster variance."""

    code: str
    title: str
    duration_minutes: str
    currency: str
    active_text: str
    segment: str
    dataset_id: str
    discount_text: str
    floor_value: str
    status_label: str


def to_regional_idle_cluster_variance_view(item: RegionalIdleClusterVariance) -> RegionalIdleClusterVarianceView:
    return RegionalIdleClusterVarianceView(
        code=item.code,
        title=item.title,
        duration_minutes=str(item.duration_minutes),
        currency=item.currency,
        active_text=f"{item.active}",
        segment=item.segment,
        dataset_id=item.dataset_id,
        discount_text=format(item.discount, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_idle_cluster_variance_views(
    items: list[RegionalIdleClusterVariance],
) -> list[RegionalIdleClusterVarianceView]:
    views: list[RegionalIdleClusterVarianceView] = []
    for item in items:
        views.append(to_regional_idle_cluster_variance_view(item))
    return views


def sum_regional_idle_cluster_variance_view(view: RegionalIdleClusterVarianceView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_discount = float(view.discount_text)
    parsed_floor_value = float(view.floor_value)
    return float(parsed_duration_minutes) + parsed_discount + parsed_floor_value


def probe_regional_idle_cluster_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-idle-cluster-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_idle_cluster_variance_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_regional_idle_cluster_variance(score: float) -> str:
    """Names the band a regional idle cluster variance score falls in."""
    if score < 24.4:
        return "minimal"
    if score < 77.4:
        return "ok"
    if score < 99.7:
        return "low"
    return "medium"
