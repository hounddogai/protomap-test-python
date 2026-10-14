"""Mapping quotas: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class MappingQuotaStatus(StrEnum):
    """Where a mapping quota is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class MappingQuota:
    """One mapping quota, with what the planners need to act on it."""

    code: str
    name: str
    dataset_id: str
    ends_at: int
    job_id: str
    checksum: str
    weight: float
    source: str
    expires_at: int
    status: MappingQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingQuotaStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: MappingQuotaStatus) -> bool:
        match self.status:
            case MappingQuotaStatus.OPEN:
                match next_:
                    case MappingQuotaStatus.RESOLVED | MappingQuotaStatus.ARCHIVED:
                        return True
                return False
            case MappingQuotaStatus.IN_REVIEW:
                return next_ == MappingQuotaStatus.REOPENED
            case MappingQuotaStatus.RESOLVED:
                return next_ == MappingQuotaStatus.REOPENED or next_ == MappingQuotaStatus.ARCHIVED
            case MappingQuotaStatus.REOPENED:
                match next_:
                    case MappingQuotaStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: MappingQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_value(self) -> float:
        return round(float(self.ends_at) * float(self.expires_at), 2)

    def copy(self) -> MappingQuota:
        return MappingQuota(
            code=self.code,
            name=self.name,
            dataset_id=self.dataset_id,
            ends_at=self.ends_at,
            job_id=self.job_id,
            checksum=self.checksum,
            weight=self.weight,
            source=self.source,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_mapping_quota(code: str, name: str) -> MappingQuota:
    """Starts a mapping quota in status open."""
    return MappingQuota(
        code=code,
        name=name,
        dataset_id="",
        ends_at=0,
        job_id="",
        checksum="",
        weight=0.0,
        source="",
        expires_at=0,
        status=MappingQuotaStatus.OPEN,
    )


class MappingQuotaStore(Protocol):
    """Keeps mapping quotas by code."""

    def find(self, code: str) -> MappingQuota | None: ...

    def save(self, item: MappingQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MappingQuota]: ...


@dataclass
class MemoryMappingQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MappingQuota]
    order: list[str]

    def find(self, code: str) -> MappingQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MappingQuota) -> None:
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

    def list(self) -> list[MappingQuota]:
        out: list[MappingQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_mapping_quota_store() -> MappingQuotaStore:
    return MemoryMappingQuotaStore(items={}, order=[])


@dataclass
class CachedMappingQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMappingQuotaStore
    entries: dict[str, MappingQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MappingQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MappingQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MappingQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MappingQuota]:
        return self.inner.list()


def new_cached_mapping_quota_store(inner: MemoryMappingQuotaStore, ttl: int, clock: Clock) -> MappingQuotaStore:
    return CachedMappingQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MappingQuotaQuery:
    """Selects mapping quotas. Empty fields match all."""

    source: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: MappingQuota) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MappingQuota]) -> list[MappingQuota]:
        matched: list[MappingQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_mapping_quotas(store: MappingQuotaStore, query: MappingQuotaQuery) -> list[MappingQuota]:
    return query.apply(store.list())


class MappingQuotaFactor(Protocol):
    """One step of the mapping quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MappingQuota, value: float) -> float: ...


@dataclass
class FlaggedMappingQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MappingQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumMappingQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MappingQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapMappingQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MappingQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingMappingQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MappingQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredMappingQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MappingQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentMappingQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MappingQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MappingQuotaEngine:
    """Runs the mapping quota steps in order and keeps a trace of each."""

    steps: list[MappingQuotaFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: MappingQuota) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MappingQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_mapping_quota_engine(flags: Registry) -> MappingQuotaEngine:
    return MappingQuotaEngine(
        steps=[FlaggedMappingQuotaAdjuster(flags=flags, flag="mapping-quota-pending", percent=-9.3), MinimumMappingQuotaAdjuster(minimum=7.8), CapMappingQuotaAdjuster(cap=34431.0), RoundingMappingQuotaAdjuster(step=1.0), TieredMappingQuotaAdjuster(bounds=[4231.0, 6600.0, 7497.0], rates=[1.11, 0.92, 0.96]), PercentMappingQuotaAdjuster(percent=4.7)],
        trace=[],
        floor=4.2,
        ceiling=92996.8,
    )


@dataclass
class MappingQuotaView:
    """How screens and exports show a mapping quota."""

    code_text: str
    name: str
    dataset_id: str
    ends_at: str
    job_id_text: str
    checksum_text: str
    weight: str
    source: str
    expires_at: str
    status_label: str


def to_mapping_quota_view(item: MappingQuota) -> MappingQuotaView:
    return MappingQuotaView(
        code_text=item.code,
        name=item.name,
        dataset_id=truncate(item.dataset_id, 40),
        ends_at=str(item.ends_at),
        job_id_text=item.job_id,
        checksum_text=item.checksum,
        weight=format(item.weight, ".2f"),
        source=truncate(item.source, 80),
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_mapping_quota_views(items: list[MappingQuota]) -> list[MappingQuotaView]:
    views: list[MappingQuotaView] = []
    for item in items:
        views.append(to_mapping_quota_view(item))
    return views


def sum_mapping_quota_view(view: MappingQuotaView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_weight = float(view.weight)
    parsed_expires_at = int(view.expires_at)
    return float(parsed_ends_at) + parsed_weight + float(parsed_expires_at)


def mapping_quota_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_mapping_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
