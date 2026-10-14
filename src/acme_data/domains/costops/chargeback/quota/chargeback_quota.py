"""Chargeback quotas: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class ChargebackQuotaStatus(StrEnum):
    """Where a chargeback quota is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ChargebackQuota:
    """One chargeback quota, with what the planners need to act on it."""

    code: str
    title: str
    currency: str
    accuracy: float
    name: str
    weight: float
    notes: str
    description: str
    schema_version: int
    watermark: int
    status: ChargebackQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackQuotaStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ChargebackQuotaStatus) -> bool:
        match self.status:
            case ChargebackQuotaStatus.OPEN:
                return next_ == ChargebackQuotaStatus.REOPENED or next_ == ChargebackQuotaStatus.ARCHIVED
            case ChargebackQuotaStatus.IN_REVIEW:
                match next_:
                    case ChargebackQuotaStatus.ARCHIVED:
                        return True
                return False
            case ChargebackQuotaStatus.RESOLVED:
                return next_ == ChargebackQuotaStatus.REOPENED or next_ == ChargebackQuotaStatus.ARCHIVED
            case ChargebackQuotaStatus.REOPENED:
                match next_:
                    case ChargebackQuotaStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ChargebackQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_total(self) -> float:
        return round(float(self.watermark) - self.weight, 2)

    def copy(self) -> ChargebackQuota:
        return ChargebackQuota(
            code=self.code,
            title=self.title,
            currency=self.currency,
            accuracy=self.accuracy,
            name=self.name,
            weight=self.weight,
            notes=self.notes,
            description=self.description,
            schema_version=self.schema_version,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_chargeback_quota(code: str, title: str) -> ChargebackQuota:
    """Starts a chargeback quota in status open."""
    return ChargebackQuota(
        code=code,
        title=title,
        currency="",
        accuracy=0.0,
        name="",
        weight=0.0,
        notes="",
        description="",
        schema_version=0,
        watermark=0,
        status=ChargebackQuotaStatus.OPEN,
    )


class ChargebackQuotaStore(Protocol):
    """Keeps chargeback quotas by code."""

    def find(self, code: str) -> ChargebackQuota | None: ...

    def save(self, item: ChargebackQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ChargebackQuota]: ...


@dataclass
class MemoryChargebackQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ChargebackQuota]
    order: list[str]

    def find(self, code: str) -> ChargebackQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ChargebackQuota) -> None:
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

    def list(self) -> list[ChargebackQuota]:
        out: list[ChargebackQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_chargeback_quota_store() -> ChargebackQuotaStore:
    return MemoryChargebackQuotaStore(items={}, order=[])


@dataclass
class CachedChargebackQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryChargebackQuotaStore
    entries: dict[str, ChargebackQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ChargebackQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ChargebackQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ChargebackQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ChargebackQuota]:
        return self.inner.list()


def new_cached_chargeback_quota_store(
    inner: MemoryChargebackQuotaStore,
    ttl: int,
    clock: Clock,
) -> ChargebackQuotaStore:
    return CachedChargebackQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ChargebackQuotaQuery:
    """Selects chargeback quotas. Empty fields match all."""

    title: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: ChargebackQuota) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ChargebackQuota]) -> list[ChargebackQuota]:
        matched: list[ChargebackQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_chargeback_quotas(store: ChargebackQuotaStore, query: ChargebackQuotaQuery) -> list[ChargebackQuota]:
    return query.apply(store.list())


class ChargebackQuotaStep(Protocol):
    """One step of the chargeback quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ChargebackQuota, value: float) -> float: ...


@dataclass
class MinimumChargebackQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ChargebackQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredChargebackQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ChargebackQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleChargebackQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ChargebackQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ChargebackQuotaWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: ChargebackQuota, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class ChargebackQuotaEngine:
    """Runs the chargeback quota steps in order and keeps a trace of each."""

    steps: list[ChargebackQuotaStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ChargebackQuota) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ChargebackQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_chargeback_quota_engine() -> ChargebackQuotaEngine:
    return ChargebackQuotaEngine(
        steps=[MinimumChargebackQuotaAdjuster(minimum=19.9), TieredChargebackQuotaAdjuster(bounds=[2937.0, 4900.0], rates=[1.09, 0.86]), TitleChargebackQuotaAdjuster(factors={"west": 1.37, "north": 1.09, "retail": 1.03}), ChargebackQuotaWeightOffsetAdjuster(weight=0.61)],
        trace=[],
        floor=4.9,
        ceiling=99109.9,
    )


def merge_chargeback_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def chargeback_quota_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
