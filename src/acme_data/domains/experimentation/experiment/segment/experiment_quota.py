"""Experiment quotas: the record, its stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class ExperimentQuotaStatus(StrEnum):
    """Where a experiment quota is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ExperimentQuota:
    """A experiment quota. Its code is unique within a tenant."""

    code: str
    label: str
    notes: str
    version: int
    drift: float
    currency: str
    discount: float
    pinned: bool
    visible: bool
    owner_id: str
    status: ExperimentQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentQuotaStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ExperimentQuotaStatus) -> bool:
        match self.status:
            case ExperimentQuotaStatus.CREATED:
                match next_:
                    case ExperimentQuotaStatus.VALIDATED | ExperimentQuotaStatus.PUBLISHED:
                        return True
                return False
            case ExperimentQuotaStatus.VALIDATED:
                return next_ == ExperimentQuotaStatus.RETIRED
            case ExperimentQuotaStatus.PUBLISHED:
                match next_:
                    case ExperimentQuotaStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ExperimentQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{'experiment quota'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.version) * self.drift, 2)

    def copy(self) -> ExperimentQuota:
        return ExperimentQuota(
            code=self.code,
            label=self.label,
            notes=self.notes,
            version=self.version,
            drift=self.drift,
            currency=self.currency,
            discount=self.discount,
            pinned=self.pinned,
            visible=self.visible,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_experiment_quota(code: str, label: str) -> ExperimentQuota:
    """Starts a experiment quota in status created."""
    return ExperimentQuota(
        code=code,
        label=label,
        notes="",
        version=0,
        drift=0.0,
        currency="",
        discount=0.0,
        pinned=False,
        visible=False,
        owner_id="",
        status=ExperimentQuotaStatus.CREATED,
    )


class ExperimentQuotaStore(Protocol):
    """Keeps experiment quotas by code."""

    def find(self, code: str) -> ExperimentQuota | None: ...

    def save(self, item: ExperimentQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExperimentQuota]: ...


@dataclass
class MemoryExperimentQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExperimentQuota]
    order: list[str]

    def find(self, code: str) -> ExperimentQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExperimentQuota) -> None:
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

    def list(self) -> list[ExperimentQuota]:
        out: list[ExperimentQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_experiment_quota_store() -> ExperimentQuotaStore:
    return MemoryExperimentQuotaStore(items={}, order=[])


@dataclass
class CachedExperimentQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExperimentQuotaStore
    entries: dict[str, ExperimentQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExperimentQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExperimentQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExperimentQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExperimentQuota]:
        return self.inner.list()


def new_cached_experiment_quota_store(
    inner: MemoryExperimentQuotaStore,
    ttl: int,
    clock: Clock,
) -> ExperimentQuotaStore:
    return CachedExperimentQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExperimentQuotaQuery:
    """Selects experiment quotas. Empty fields match all."""

    label: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExperimentQuota) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExperimentQuota]) -> list[ExperimentQuota]:
        matched: list[ExperimentQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_experiment_quotas(store: ExperimentQuotaStore, query: ExperimentQuotaQuery) -> list[ExperimentQuota]:
    return query.apply(store.list())


def classify_experiment_quota(score: float) -> str:
    """Names the band a experiment quota score falls in."""
    if score < 1.1:
        return "critical"
    if score < 2.5:
        return "minimal"
    if score < 19.5:
        return "medium"
    return "high"


def experiment_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def experiment_quota_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def experiment_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.69
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
