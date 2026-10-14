"""Seasonal query cost estimates: the record, its stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class SeasonalQueryCostEstimateStatus(StrEnum):
    """Where a seasonal query cost estimate is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SeasonalQueryCostEstimate:
    """One seasonal query cost estimate, with what the planners need to act on it."""

    code: str
    label: str
    channel: str
    feature_name: str
    dataset_id: str
    version: int
    phone: str
    status: SeasonalQueryCostEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalQueryCostEstimateStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SeasonalQueryCostEstimateStatus) -> bool:
        match self.status:
            case SeasonalQueryCostEstimateStatus.IDLE:
                return next_ == SeasonalQueryCostEstimateStatus.DRAINING or next_ == SeasonalQueryCostEstimateStatus.STOPPED
            case SeasonalQueryCostEstimateStatus.WARMING:
                match next_:
                    case SeasonalQueryCostEstimateStatus.READY | SeasonalQueryCostEstimateStatus.DRAINING:
                        return True
                return False
            case SeasonalQueryCostEstimateStatus.READY:
                match next_:
                    case SeasonalQueryCostEstimateStatus.DRAINING:
                        return True
                return False
            case SeasonalQueryCostEstimateStatus.DRAINING:
                match next_:
                    case SeasonalQueryCostEstimateStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalQueryCostEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal query cost estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{'seasonal query cost estimate'} {self.code}"

    def measured_value(self) -> float:
        return float(self.version)

    def copy(self) -> SeasonalQueryCostEstimate:
        return SeasonalQueryCostEstimate(
            code=self.code,
            label=self.label,
            channel=self.channel,
            feature_name=self.feature_name,
            dataset_id=self.dataset_id,
            version=self.version,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_seasonal_query_cost_estimate(code: str, label: str) -> SeasonalQueryCostEstimate:
    """Starts a seasonal query cost estimate in status idle."""
    return SeasonalQueryCostEstimate(
        code=code,
        label=label,
        channel="",
        feature_name="",
        dataset_id="",
        version=0,
        phone="",
        status=SeasonalQueryCostEstimateStatus.IDLE,
    )


class SeasonalQueryCostEstimateStore(Protocol):
    """Keeps seasonal query cost estimates by code."""

    def find(self, code: str) -> SeasonalQueryCostEstimate | None: ...

    def save(self, item: SeasonalQueryCostEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalQueryCostEstimate]: ...


@dataclass
class MemorySeasonalQueryCostEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalQueryCostEstimate]
    order: list[str]

    def find(self, code: str) -> SeasonalQueryCostEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalQueryCostEstimate) -> None:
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

    def list(self) -> list[SeasonalQueryCostEstimate]:
        out: list[SeasonalQueryCostEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_query_cost_estimate_store() -> SeasonalQueryCostEstimateStore:
    return MemorySeasonalQueryCostEstimateStore(items={}, order=[])


@dataclass
class CachedSeasonalQueryCostEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalQueryCostEstimateStore
    entries: dict[str, SeasonalQueryCostEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalQueryCostEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalQueryCostEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalQueryCostEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalQueryCostEstimate]:
        return self.inner.list()


def new_cached_seasonal_query_cost_estimate_store(
    inner: MemorySeasonalQueryCostEstimateStore,
    ttl: int,
    clock: Clock,
) -> SeasonalQueryCostEstimateStore:
    return CachedSeasonalQueryCostEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalQueryCostEstimateQuery:
    """Selects seasonal query cost estimates. Empty fields match all."""

    channel: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalQueryCostEstimate) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalQueryCostEstimate]) -> list[SeasonalQueryCostEstimate]:
        matched: list[SeasonalQueryCostEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_query_cost_estimates(
    store: SeasonalQueryCostEstimateStore,
    query: SeasonalQueryCostEstimateQuery,
) -> list[SeasonalQueryCostEstimate]:
    return query.apply(store.list())


def classify_seasonal_query_cost_estimate(score: float) -> str:
    """Names the band a seasonal query cost estimate score falls in."""
    if score < 46.4:
        return "medium"
    if score < 80.2:
        return "critical"
    if score < 88.8:
        return "minimal"
    return "high"


def merge_seasonal_query_cost_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def seasonal_query_cost_estimate_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
