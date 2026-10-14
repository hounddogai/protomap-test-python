"""Cache entry digests: the record, its validation rules, stores, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.claim.legacy_query_plan_estimate import LegacyQueryPlanEstimate
from acme_data.domains.semantic.query_plan.claim.tiered_query_plan_batch import tiered_query_plan_batch_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CacheEntryDigestStatus(StrEnum):
    """Where a cache entry digest is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CacheEntryDigest:
    """A cache entry digest as the cache entry team keeps it."""

    code: str
    name: str
    partition: str
    label: str
    currency: str
    reviewer: str
    accuracy: float
    status: CacheEntryDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryDigestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CacheEntryDigestStatus) -> bool:
        match self.status:
            case CacheEntryDigestStatus.REQUESTED:
                match next_:
                    case CacheEntryDigestStatus.GRANTED | CacheEntryDigestStatus.REVOKED:
                        return True
                return False
            case CacheEntryDigestStatus.GRANTED:
                return next_ == CacheEntryDigestStatus.REVOKED
            case CacheEntryDigestStatus.REVOKED:
                match next_:
                    case CacheEntryDigestStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CacheEntryDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'cache entry digest'} {self.code}"

    def measured_value(self) -> float:
        return self.accuracy

    def copy(self) -> CacheEntryDigest:
        return CacheEntryDigest(
            code=self.code,
            name=self.name,
            partition=self.partition,
            label=self.label,
            currency=self.currency,
            reviewer=self.reviewer,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_cache_entry_digest(code: str, name: str) -> CacheEntryDigest:
    """Starts a cache entry digest in status requested."""
    return CacheEntryDigest(
        code=code,
        name=name,
        partition="",
        label="",
        currency="",
        reviewer="",
        accuracy=0.0,
        status=CacheEntryDigestStatus.REQUESTED,
    )


class CacheEntryDigestRule(Protocol):
    """A rule a cache entry digest must pass. Check returns its problems, or none."""

    def check(self, item: CacheEntryDigest) -> list[str]: ...


@dataclass
class CacheEntryDigestAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: CacheEntryDigest) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class CacheEntryDigestPartitionLengthRule:
    max_length: int

    def check(self, item: CacheEntryDigest) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryDigestRequiredLabelRule:
    message: str

    def check(self, item: CacheEntryDigest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryDigestNameLengthRule:
    max_length: int

    def check(self, item: CacheEntryDigest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryDigestAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CacheEntryDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class CacheEntryDigestValidator:
    """Runs every rule of a cache entry digest."""

    rules: list[CacheEntryDigestRule]

    def validate(self, item: CacheEntryDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CacheEntryDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CacheEntryDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cache_entry_digest_validator() -> CacheEntryDigestValidator:
    return CacheEntryDigestValidator(
        rules=[CacheEntryDigestAccuracyRangeRule(min=9.4, max=3665.5), CacheEntryDigestPartitionLengthRule(max_length=3600), CacheEntryDigestRequiredLabelRule(message="cache entry digest needs an entry"), CacheEntryDigestNameLengthRule(max_length=1000), CacheEntryDigestAllowedCodeRule(allowed=[])],
    )


class CacheEntryDigestStore(Protocol):
    """Keeps cache entry digests by code."""

    def find(self, code: str) -> CacheEntryDigest | None: ...

    def save(self, item: CacheEntryDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntryDigest]: ...


@dataclass
class MemoryCacheEntryDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntryDigest]
    order: list[str]

    def find(self, code: str) -> CacheEntryDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntryDigest) -> None:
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

    def list(self) -> list[CacheEntryDigest]:
        out: list[CacheEntryDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_digest_store() -> CacheEntryDigestStore:
    return MemoryCacheEntryDigestStore(items={}, order=[])


@dataclass
class CachedCacheEntryDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntryDigestStore
    entries: dict[str, CacheEntryDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntryDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntryDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntryDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntryDigest]:
        return self.inner.list()


def new_cached_cache_entry_digest_store(
    inner: MemoryCacheEntryDigestStore,
    ttl: int,
    clock: Clock,
) -> CacheEntryDigestStore:
    return CachedCacheEntryDigestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CacheEntryDigestQuery:
    """Selects cache entry digests. Empty fields match all."""

    name: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntryDigest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntryDigest]) -> list[CacheEntryDigest]:
        matched: list[CacheEntryDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_digests(store: CacheEntryDigestStore, query: CacheEntryDigestQuery) -> list[CacheEntryDigest]:
    return query.apply(store.list())


class CacheEntryDigestModifier(Protocol):
    """One step of the cache entry digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CacheEntryDigest, value: float) -> float: ...


@dataclass
class CacheEntryDigestAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: CacheEntryDigest, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class CapCacheEntryDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CacheEntryDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredCacheEntryDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CacheEntryDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumCacheEntryDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CacheEntryDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NameCacheEntryDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: CacheEntryDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingCacheEntryDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CacheEntryDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CacheEntryDigestEngine:
    """Runs the cache entry digest steps in order and keeps a trace of each."""

    steps: list[CacheEntryDigestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CacheEntryDigest) -> float:
        current = item.measured_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CacheEntryDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_cache_entry_digest_engine() -> CacheEntryDigestEngine:
    return CacheEntryDigestEngine(
        steps=[CacheEntryDigestAccuracyOffsetAdjuster(weight=1.64), CapCacheEntryDigestAdjuster(cap=39639.0), TieredCacheEntryDigestAdjuster(bounds=[221.0, 1593.0, 3701.0, 9934.0], rates=[1.05, 0.92, 1.08, 1.12]), MinimumCacheEntryDigestAdjuster(minimum=22.9), NameCacheEntryDigestAdjuster(factors={"north": 0.93}), RoundingCacheEntryDigestAdjuster(step=1.0)],
        trace=[],
        floor=3.3,
        ceiling=7700.1,
    )


@dataclass
class CacheEntryDigestReport:
    """Totals of cache entry digests by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_cache_entry_digest_report(
    title: str,
    items: list[CacheEntryDigest],
    clock: Clock,
) -> CacheEntryDigestReport:
    groups: dict[str, list[CacheEntryDigest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CacheEntryDigest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return CacheEntryDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def cache_entry_digest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.29
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def cache_entry_digest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def probe_cache_entry_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cache-entry-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_cache_entry_digest_code(code: str) -> str:
    """Puts a cache entry digest code in its canonical CED- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CED-"):
        return clean
    return f"CED-{clean.replace(' ', '-')}"


def summarize_legacy_query_plan_estimates_for_digest(items: list[LegacyQueryPlanEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_cache_entry_digests_from_estimate(items: list[LegacyQueryPlanEstimate]) -> list[CacheEntryDigest]:
    out: list[CacheEntryDigest] = []
    for item in items:
        derived = new_cache_entry_digest(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def merge_cache_entry_digest(item: CacheEntryDigest) -> str:
    return tiered_query_plan_batch_bucket(item.measured_value())
