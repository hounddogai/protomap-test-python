"""Storage tier estimates: the record, its validation rules, stores, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.tier.legacy_idle_cluster_ledger import (
    LegacyIdleClusterLedger,
    classify_legacy_idle_cluster_ledger,
)
from acme_data.domains.costops.storage_tier.digest.rolling_storage_tier_digest import (
    rolling_storage_tier_digest_bucket,
)
from acme_data.domains.costops.storage_tier.digest.scheduled_storage_tier_preference import (
    ScheduledStorageTierPreference,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class StorageTierEstimateStatus(StrEnum):
    """Where a storage tier estimate is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StorageTierEstimate:
    """A storage tier estimate as the storage tier team keeps it."""

    code: str
    title: str
    retries: int
    category: str
    external_ref: str
    updated_at: int
    freshness_hours: int
    pinned: bool
    status: StorageTierEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierEstimateStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StorageTierEstimateStatus) -> bool:
        match self.status:
            case StorageTierEstimateStatus.CREATED:
                match next_:
                    case StorageTierEstimateStatus.PUBLISHED:
                        return True
                return False
            case StorageTierEstimateStatus.VALIDATED:
                return next_ == StorageTierEstimateStatus.PUBLISHED or next_ == StorageTierEstimateStatus.RETIRED
            case StorageTierEstimateStatus.PUBLISHED:
                return next_ == StorageTierEstimateStatus.RETIRED
        return False

    def move_to(self, next_: StorageTierEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'storage tier estimate'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.retries) * float(self.freshness_hours), 2)

    def copy(self) -> StorageTierEstimate:
        return StorageTierEstimate(
            code=self.code,
            title=self.title,
            retries=self.retries,
            category=self.category,
            external_ref=self.external_ref,
            updated_at=self.updated_at,
            freshness_hours=self.freshness_hours,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_storage_tier_estimate(code: str, title: str) -> StorageTierEstimate:
    """Starts a storage tier estimate in status created."""
    return StorageTierEstimate(
        code=code,
        title=title,
        retries=0,
        category="",
        external_ref="",
        updated_at=0,
        freshness_hours=0,
        pinned=False,
        status=StorageTierEstimateStatus.CREATED,
    )


class StorageTierEstimateRule(Protocol):
    """A rule a storage tier estimate must pass. Check returns its problems, or none."""

    def check(self, item: StorageTierEstimate) -> list[str]: ...


@dataclass
class StorageTierEstimateRequiredCategoryRule:
    message: str

    def check(self, item: StorageTierEstimate) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierEstimateCodePrefixRule:
    prefix: str

    def check(self, item: StorageTierEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StorageTierEstimateExternalRefLengthRule:
    max_length: int

    def check(self, item: StorageTierEstimate) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierEstimateRequiredExternalRefRule:
    message: str

    def check(self, item: StorageTierEstimate) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierEstimateValidator:
    """Runs every rule of a storage tier estimate."""

    rules: list[StorageTierEstimateRule]

    def validate(self, item: StorageTierEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StorageTierEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StorageTierEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_storage_tier_estimate_validator() -> StorageTierEstimateValidator:
    return StorageTierEstimateValidator(
        rules=[StorageTierEstimateRequiredCategoryRule(message="storage tier estimate needs this field"), StorageTierEstimateCodePrefixRule(prefix="OPS"), StorageTierEstimateExternalRefLengthRule(max_length=86400), StorageTierEstimateRequiredExternalRefRule(message="storage tier estimate needs an entry")],
    )


class StorageTierEstimateStore(Protocol):
    """Keeps storage tier estimates by code."""

    def find(self, code: str) -> StorageTierEstimate | None: ...

    def save(self, item: StorageTierEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StorageTierEstimate]: ...


@dataclass
class MemoryStorageTierEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StorageTierEstimate]
    order: list[str]

    def find(self, code: str) -> StorageTierEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StorageTierEstimate) -> None:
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

    def list(self) -> list[StorageTierEstimate]:
        out: list[StorageTierEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_storage_tier_estimate_store() -> StorageTierEstimateStore:
    return MemoryStorageTierEstimateStore(items={}, order=[])


@dataclass
class CachedStorageTierEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStorageTierEstimateStore
    entries: dict[str, StorageTierEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StorageTierEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StorageTierEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StorageTierEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StorageTierEstimate]:
        return self.inner.list()


def new_cached_storage_tier_estimate_store(
    inner: MemoryStorageTierEstimateStore,
    ttl: int,
    clock: Clock,
) -> StorageTierEstimateStore:
    return CachedStorageTierEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StorageTierEstimateQuery:
    """Selects storage tier estimates. Empty fields match all."""

    category: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: StorageTierEstimate) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StorageTierEstimate]) -> list[StorageTierEstimate]:
        matched: list[StorageTierEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_storage_tier_estimates(
    store: StorageTierEstimateStore,
    query: StorageTierEstimateQuery,
) -> list[StorageTierEstimate]:
    return query.apply(store.list())


class StorageTierEstimateStep(Protocol):
    """One step of the storage tier estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StorageTierEstimate, value: float) -> float: ...


@dataclass
class RoundingStorageTierEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StorageTierEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class StorageTierEstimateUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: StorageTierEstimate, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class CapStorageTierEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StorageTierEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StorageTierEstimateEngine:
    """Runs the storage tier estimate steps in order and keeps a trace of each."""

    steps: list[StorageTierEstimateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StorageTierEstimate) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StorageTierEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_storage_tier_estimate_engine() -> StorageTierEstimateEngine:
    return StorageTierEstimateEngine(
        steps=[RoundingStorageTierEstimateAdjuster(step=0.25), StorageTierEstimateUpdatedAtOffsetAdjuster(weight=0.84), CapStorageTierEstimateAdjuster(cap=13456.0)],
        trace=[],
        floor=0.4,
        ceiling=13790.5,
    )


def storage_tier_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.21
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def storage_tier_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def merge_storage_tier_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_legacy_idle_cluster_ledgers_for_estimate(items: list[LegacyIdleClusterLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_storage_tier_estimates_from_ledger(items: list[LegacyIdleClusterLedger]) -> list[StorageTierEstimate]:
    out: list[StorageTierEstimate] = []
    for item in items:
        derived = new_storage_tier_estimate(item.code + "-next", item.label())
        out.append(derived)
    return out


def estimate_storage_tier_estimate(item: StorageTierEstimate) -> str:
    return classify_legacy_idle_cluster_ledger(item.weighted_value())


def summarize_scheduled_storage_tier_preferences_for_estimate(
    items: list[ScheduledStorageTierPreference],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_storage_tier_estimates_from_preference(
    items: list[ScheduledStorageTierPreference],
) -> list[StorageTierEstimate]:
    out: list[StorageTierEstimate] = []
    for item in items:
        derived = new_storage_tier_estimate(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def normalize_storage_tier_estimate(item: StorageTierEstimate) -> str:
    return rolling_storage_tier_digest_bucket(item.weighted_value())
