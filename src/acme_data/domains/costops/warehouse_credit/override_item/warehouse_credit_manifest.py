"""Warehouse credit manifests: the record, its validation rules, stores, calculation, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.checkpoint.regional_chargeback_manifest import RegionalChargebackManifest
from acme_data.domains.costops.chargeback.checkpoint.regional_chargeback_reservation import (
    regional_chargeback_reservation_weight,
)
from acme_data.domains.costops.idle_cluster.batch.idle_cluster_batch import IdleClusterBatch
from acme_data.domains.costops.idle_cluster.batch.primary_idle_cluster_reservation import (
    normalize_primary_idle_cluster_reservation_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class WarehouseCreditManifestStatus(StrEnum):
    """Where a warehouse credit manifest is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WarehouseCreditManifest:
    """A warehouse credit manifest. Its code is unique within a tenant."""

    code: str
    name: str
    starts_at: int
    grace_days: int
    revision: int
    summary: str
    sequence: int
    status: WarehouseCreditManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditManifestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditManifestStatus) -> bool:
        match self.status:
            case WarehouseCreditManifestStatus.CREATED:
                match next_:
                    case WarehouseCreditManifestStatus.VALIDATED | WarehouseCreditManifestStatus.PUBLISHED:
                        return True
                return False
            case WarehouseCreditManifestStatus.VALIDATED:
                return next_ == WarehouseCreditManifestStatus.RETIRED
            case WarehouseCreditManifestStatus.PUBLISHED:
                match next_:
                    case WarehouseCreditManifestStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: WarehouseCreditManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{'warehouse credit manifest'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.sequence) - float(self.starts_at), 2)

    def copy(self) -> WarehouseCreditManifest:
        return WarehouseCreditManifest(
            code=self.code,
            name=self.name,
            starts_at=self.starts_at,
            grace_days=self.grace_days,
            revision=self.revision,
            summary=self.summary,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_warehouse_credit_manifest(code: str, name: str) -> WarehouseCreditManifest:
    """Starts a warehouse credit manifest in status created."""
    return WarehouseCreditManifest(
        code=code,
        name=name,
        starts_at=0,
        grace_days=0,
        revision=0,
        summary="",
        sequence=0,
        status=WarehouseCreditManifestStatus.CREATED,
    )


class WarehouseCreditManifestRule(Protocol):
    """A rule a warehouse credit manifest must pass. Check returns its problems, or none."""

    def check(self, item: WarehouseCreditManifest) -> list[str]: ...


@dataclass
class WarehouseCreditManifestSummaryLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditManifest) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditManifestRequiredNameRule:
    message: str

    def check(self, item: WarehouseCreditManifest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditManifestRequiredSummaryRule:
    message: str

    def check(self, item: WarehouseCreditManifest) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditManifestGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: WarehouseCreditManifest) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WarehouseCreditManifestStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: WarehouseCreditManifest) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WarehouseCreditManifestValidator:
    """Runs every rule of a warehouse credit manifest."""

    rules: list[WarehouseCreditManifestRule]

    def validate(self, item: WarehouseCreditManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WarehouseCreditManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WarehouseCreditManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_warehouse_credit_manifest_validator() -> WarehouseCreditManifestValidator:
    return WarehouseCreditManifestValidator(
        rules=[WarehouseCreditManifestSummaryLengthRule(max_length=64), WarehouseCreditManifestRequiredNameRule(message="warehouse credit manifest needs a value"), WarehouseCreditManifestRequiredSummaryRule(message="warehouse credit manifest needs a value"), WarehouseCreditManifestGraceDaysRangeRule(min=255, max=3600), WarehouseCreditManifestStartsAtRangeRule(min=255, max=86400)],
    )


class WarehouseCreditManifestStore(Protocol):
    """Keeps warehouse credit manifests by code."""

    def find(self, code: str) -> WarehouseCreditManifest | None: ...

    def save(self, item: WarehouseCreditManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WarehouseCreditManifest]: ...


@dataclass
class MemoryWarehouseCreditManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WarehouseCreditManifest]
    order: list[str]

    def find(self, code: str) -> WarehouseCreditManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WarehouseCreditManifest) -> None:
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

    def list(self) -> list[WarehouseCreditManifest]:
        out: list[WarehouseCreditManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_warehouse_credit_manifest_store() -> WarehouseCreditManifestStore:
    return MemoryWarehouseCreditManifestStore(items={}, order=[])


@dataclass
class CachedWarehouseCreditManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWarehouseCreditManifestStore
    entries: dict[str, WarehouseCreditManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WarehouseCreditManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WarehouseCreditManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WarehouseCreditManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WarehouseCreditManifest]:
        return self.inner.list()


def new_cached_warehouse_credit_manifest_store(
    inner: MemoryWarehouseCreditManifestStore,
    ttl: int,
    clock: Clock,
) -> WarehouseCreditManifestStore:
    return CachedWarehouseCreditManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WarehouseCreditManifestQuery:
    """Selects warehouse credit manifests. Empty fields match all."""

    name: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: WarehouseCreditManifest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WarehouseCreditManifest]) -> list[WarehouseCreditManifest]:
        matched: list[WarehouseCreditManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_warehouse_credit_manifests(
    store: WarehouseCreditManifestStore,
    query: WarehouseCreditManifestQuery,
) -> list[WarehouseCreditManifest]:
    return query.apply(store.list())


class WarehouseCreditManifestStep(Protocol):
    """One step of the warehouse credit manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WarehouseCreditManifest, value: float) -> float: ...


@dataclass
class MinimumWarehouseCreditManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WarehouseCreditManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentWarehouseCreditManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WarehouseCreditManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredWarehouseCreditManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WarehouseCreditManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class WarehouseCreditManifestEngine:
    """Runs the warehouse credit manifest steps in order and keeps a trace of each."""

    steps: list[WarehouseCreditManifestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WarehouseCreditManifest) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WarehouseCreditManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_warehouse_credit_manifest_engine() -> WarehouseCreditManifestEngine:
    return WarehouseCreditManifestEngine(
        steps=[MinimumWarehouseCreditManifestAdjuster(minimum=42.9), PercentWarehouseCreditManifestAdjuster(percent=-7.8), TieredWarehouseCreditManifestAdjuster(bounds=[5137.0, 7606.0], rates=[0.97, 1.09])],
        trace=[],
        floor=2.3,
        ceiling=25128.7,
    )


def merge_warehouse_credit_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def warehouse_credit_manifest_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_idle_cluster_batches_for_manifest(items: list[IdleClusterBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_warehouse_credit_manifests_from_batch(items: list[IdleClusterBatch]) -> list[WarehouseCreditManifest]:
    out: list[WarehouseCreditManifest] = []
    for item in items:
        derived = new_warehouse_credit_manifest(item.code + "-draft", item.label())
        out.append(derived)
    return out


def derive_warehouse_credit_manifest(item: WarehouseCreditManifest) -> str:
    return normalize_primary_idle_cluster_reservation_code(item.code)


def summarize_regional_chargeback_manifests_for_manifest(
    items: list[RegionalChargebackManifest],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_warehouse_credit_manifests_from_manifest(
    items: list[RegionalChargebackManifest],
) -> list[WarehouseCreditManifest]:
    out: list[WarehouseCreditManifest] = []
    for item in items:
        derived = new_warehouse_credit_manifest(item.code + "-next", item.label())
        out.append(derived)
    return out


def allocate_warehouse_credit_manifest(item: WarehouseCreditManifest) -> float:
    return regional_chargeback_reservation_weight(9, True)
