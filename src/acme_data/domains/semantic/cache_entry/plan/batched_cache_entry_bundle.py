"""Batched cache entry bundles: the record, its validation rules, stores, calculation, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.pending_entry_preference.cache_entry_budget import (
    cache_entry_budget_bucket,
)
from acme_data.domains.semantic.cache_entry.pending_entry_preference.lenient_cache_entry_preference import (
    LenientCacheEntryPreference,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class BatchedCacheEntryBundleStatus(StrEnum):
    """Where a batched cache entry bundle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BatchedCacheEntryBundle:
    """The record of a batched cache entry bundle and its current status."""

    code: str
    name: str
    active: bool
    column: str
    country: str
    retries: int
    score: float
    checksum: str
    schema_version: int
    unit: str
    status: BatchedCacheEntryBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedCacheEntryBundleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedCacheEntryBundleStatus) -> bool:
        match self.status:
            case BatchedCacheEntryBundleStatus.CREATED:
                return next_ == BatchedCacheEntryBundleStatus.VALIDATED
            case BatchedCacheEntryBundleStatus.VALIDATED:
                match next_:
                    case BatchedCacheEntryBundleStatus.RETIRED:
                        return True
                return False
            case BatchedCacheEntryBundleStatus.PUBLISHED:
                match next_:
                    case BatchedCacheEntryBundleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedCacheEntryBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched cache entry bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_volume(self) -> float:
        return round(float(self.schema_version) * self.score, 2)

    def copy(self) -> BatchedCacheEntryBundle:
        return BatchedCacheEntryBundle(
            code=self.code,
            name=self.name,
            active=self.active,
            column=self.column,
            country=self.country,
            retries=self.retries,
            score=self.score,
            checksum=self.checksum,
            schema_version=self.schema_version,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_batched_cache_entry_bundle(code: str, name: str) -> BatchedCacheEntryBundle:
    """Starts a batched cache entry bundle in status created."""
    return BatchedCacheEntryBundle(
        code=code,
        name=name,
        active=False,
        column="",
        country="",
        retries=0,
        score=0.0,
        checksum="",
        schema_version=0,
        unit="",
        status=BatchedCacheEntryBundleStatus.CREATED,
    )


class BatchedCacheEntryBundleRule(Protocol):
    """A rule a batched cache entry bundle must pass. Check returns its problems, or none."""

    def check(self, item: BatchedCacheEntryBundle) -> list[str]: ...


@dataclass
class BatchedCacheEntryBundleCountryLengthRule:
    max_length: int

    def check(self, item: BatchedCacheEntryBundle) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedCacheEntryBundleRequiredColumnRule:
    message: str

    def check(self, item: BatchedCacheEntryBundle) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedCacheEntryBundleRequiredNameRule:
    message: str

    def check(self, item: BatchedCacheEntryBundle) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedCacheEntryBundleRequiredCodeRule:
    message: str

    def check(self, item: BatchedCacheEntryBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedCacheEntryBundleScoreRangeRule:
    min: float
    max: float

    def check(self, item: BatchedCacheEntryBundle) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedCacheEntryBundleCodePrefixRule:
    prefix: str

    def check(self, item: BatchedCacheEntryBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedCacheEntryBundleValidator:
    """Runs every rule of a batched cache entry bundle."""

    rules: list[BatchedCacheEntryBundleRule]

    def validate(self, item: BatchedCacheEntryBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedCacheEntryBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedCacheEntryBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_cache_entry_bundle_validator() -> BatchedCacheEntryBundleValidator:
    return BatchedCacheEntryBundleValidator(
        rules=[BatchedCacheEntryBundleCountryLengthRule(max_length=16), BatchedCacheEntryBundleRequiredColumnRule(message="batched cache entry bundle needs a value"), BatchedCacheEntryBundleRequiredNameRule(message="batched cache entry bundle needs this field"), BatchedCacheEntryBundleRequiredCodeRule(message="batched cache entry bundle needs a value"), BatchedCacheEntryBundleScoreRangeRule(min=9.0, max=1063.3), BatchedCacheEntryBundleCodePrefixRule(prefix="REF")],
    )


class BatchedCacheEntryBundleStore(Protocol):
    """Keeps batched cache entry bundles by code."""

    def find(self, code: str) -> BatchedCacheEntryBundle | None: ...

    def save(self, item: BatchedCacheEntryBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedCacheEntryBundle]: ...


@dataclass
class MemoryBatchedCacheEntryBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedCacheEntryBundle]
    order: list[str]

    def find(self, code: str) -> BatchedCacheEntryBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedCacheEntryBundle) -> None:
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

    def list(self) -> list[BatchedCacheEntryBundle]:
        out: list[BatchedCacheEntryBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_cache_entry_bundle_store() -> BatchedCacheEntryBundleStore:
    return MemoryBatchedCacheEntryBundleStore(items={}, order=[])


@dataclass
class CachedBatchedCacheEntryBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedCacheEntryBundleStore
    entries: dict[str, BatchedCacheEntryBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedCacheEntryBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedCacheEntryBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedCacheEntryBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedCacheEntryBundle]:
        return self.inner.list()


def new_cached_batched_cache_entry_bundle_store(
    inner: MemoryBatchedCacheEntryBundleStore,
    ttl: int,
    clock: Clock,
) -> BatchedCacheEntryBundleStore:
    return CachedBatchedCacheEntryBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedCacheEntryBundleQuery:
    """Selects batched cache entry bundles. Empty fields match all."""

    country: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedCacheEntryBundle) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedCacheEntryBundle]) -> list[BatchedCacheEntryBundle]:
        matched: list[BatchedCacheEntryBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_cache_entry_bundles(
    store: BatchedCacheEntryBundleStore,
    query: BatchedCacheEntryBundleQuery,
) -> list[BatchedCacheEntryBundle]:
    return query.apply(store.list())


class BatchedCacheEntryBundleAdjuster(Protocol):
    """One step of the batched cache entry bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedCacheEntryBundle, value: float) -> float: ...


@dataclass
class MinimumBatchedCacheEntryBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedCacheEntryBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentBatchedCacheEntryBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedCacheEntryBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingBatchedCacheEntryBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedCacheEntryBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CountryBatchedCacheEntryBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: BatchedCacheEntryBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapBatchedCacheEntryBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedCacheEntryBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredBatchedCacheEntryBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedCacheEntryBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BatchedCacheEntryBundleEngine:
    """Runs the batched cache entry bundle steps in order and keeps a trace of each."""

    steps: list[BatchedCacheEntryBundleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BatchedCacheEntryBundle) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedCacheEntryBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_batched_cache_entry_bundle_engine() -> BatchedCacheEntryBundleEngine:
    return BatchedCacheEntryBundleEngine(
        steps=[MinimumBatchedCacheEntryBundleAdjuster(minimum=34.5), PercentBatchedCacheEntryBundleAdjuster(percent=-23.6), RoundingBatchedCacheEntryBundleAdjuster(step=0.1), CountryBatchedCacheEntryBundleAdjuster(factors={"online": 1.27}), CapBatchedCacheEntryBundleAdjuster(cap=27322.0), TieredBatchedCacheEntryBundleAdjuster(bounds=[1046.0, 2038.0, 3588.0], rates=[0.84, 1.11, 1.11])],
        trace=[],
        floor=0.1,
        ceiling=4993.0,
    )


def merge_batched_cache_entry_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_batched_cache_entry_bundle(score: float) -> str:
    """Names the band a batched cache entry bundle score falls in."""
    if score < 25.8:
        return "critical"
    if score < 28.9:
        return "watch"
    if score < 58.1:
        return "minimal"
    if score < 71.7:
        return "elevated"
    return "medium"


def batched_cache_entry_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 59574.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 59574.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_lenient_cache_entry_preferences_for_bundle(
    items: list[LenientCacheEntryPreference],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_batched_cache_entry_bundles_from_preference(
    items: list[LenientCacheEntryPreference],
) -> list[BatchedCacheEntryBundle]:
    out: list[BatchedCacheEntryBundle] = []
    for item in items:
        derived = new_batched_cache_entry_bundle(item.code + "-next", item.label())
        out.append(derived)
    return out


def classify_batched_cache_entry_bundle_extra(item: BatchedCacheEntryBundle) -> str:
    return cache_entry_budget_bucket(item.weighted_volume())
