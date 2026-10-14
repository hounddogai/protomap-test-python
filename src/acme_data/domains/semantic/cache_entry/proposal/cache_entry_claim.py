"""Cache entry claims: the record, its validation rules, stores, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.bundle.query_plan_notice import QueryPlanNotice
from acme_data.domains.semantic.query_plan.bundle.query_plan_tier import normalize_query_plan_tier_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CacheEntryClaimStatus(StrEnum):
    """Where a cache entry claim is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CacheEntryClaim:
    """One cache entry claim, with what the planners need to act on it."""

    code: str
    title: str
    updated_at: int
    timezone: str
    dataset_id: str
    status: CacheEntryClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryClaimStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CacheEntryClaimStatus) -> bool:
        match self.status:
            case CacheEntryClaimStatus.REQUESTED:
                match next_:
                    case CacheEntryClaimStatus.GRANTED:
                        return True
                return False
            case CacheEntryClaimStatus.GRANTED:
                return next_ == CacheEntryClaimStatus.REVOKED or next_ == CacheEntryClaimStatus.EXPIRED
            case CacheEntryClaimStatus.REVOKED:
                return next_ == CacheEntryClaimStatus.EXPIRED
        return False

    def move_to(self, next_: CacheEntryClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'cache entry claim'} {self.code}"

    def measured_value(self) -> float:
        return float(self.updated_at)

    def copy(self) -> CacheEntryClaim:
        return CacheEntryClaim(
            code=self.code,
            title=self.title,
            updated_at=self.updated_at,
            timezone=self.timezone,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_cache_entry_claim(code: str, title: str) -> CacheEntryClaim:
    """Starts a cache entry claim in status requested."""
    return CacheEntryClaim(
        code=code,
        title=title,
        updated_at=0,
        timezone="",
        dataset_id="",
        status=CacheEntryClaimStatus.REQUESTED,
    )


class CacheEntryClaimRule(Protocol):
    """A rule a cache entry claim must pass. Check returns its problems, or none."""

    def check(self, item: CacheEntryClaim) -> list[str]: ...


@dataclass
class CacheEntryClaimRequiredTimezoneRule:
    message: str

    def check(self, item: CacheEntryClaim) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryClaimRequiredDatasetIdRule:
    message: str

    def check(self, item: CacheEntryClaim) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryClaimDatasetIdLengthRule:
    max_length: int

    def check(self, item: CacheEntryClaim) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryClaimRequiredTitleRule:
    message: str

    def check(self, item: CacheEntryClaim) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryClaimUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: CacheEntryClaim) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class CacheEntryClaimValidator:
    """Runs every rule of a cache entry claim."""

    rules: list[CacheEntryClaimRule]

    def validate(self, item: CacheEntryClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CacheEntryClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CacheEntryClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cache_entry_claim_validator() -> CacheEntryClaimValidator:
    return CacheEntryClaimValidator(
        rules=[CacheEntryClaimRequiredTimezoneRule(message="cache entry claim needs a value"), CacheEntryClaimRequiredDatasetIdRule(message="cache entry claim needs an entry"), CacheEntryClaimDatasetIdLengthRule(max_length=1000), CacheEntryClaimRequiredTitleRule(message="cache entry claim needs an entry"), CacheEntryClaimUpdatedAtRangeRule(min=255, max=3600)],
    )


class CacheEntryClaimStore(Protocol):
    """Keeps cache entry claims by code."""

    def find(self, code: str) -> CacheEntryClaim | None: ...

    def save(self, item: CacheEntryClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntryClaim]: ...


@dataclass
class MemoryCacheEntryClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntryClaim]
    order: list[str]

    def find(self, code: str) -> CacheEntryClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntryClaim) -> None:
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

    def list(self) -> list[CacheEntryClaim]:
        out: list[CacheEntryClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_claim_store() -> CacheEntryClaimStore:
    return MemoryCacheEntryClaimStore(items={}, order=[])


@dataclass
class CachedCacheEntryClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntryClaimStore
    entries: dict[str, CacheEntryClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntryClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntryClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntryClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntryClaim]:
        return self.inner.list()


def new_cached_cache_entry_claim_store(
    inner: MemoryCacheEntryClaimStore,
    ttl: int,
    clock: Clock,
) -> CacheEntryClaimStore:
    return CachedCacheEntryClaimStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CacheEntryClaimQuery:
    """Selects cache entry claims. Empty fields match all."""

    title: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntryClaim) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntryClaim]) -> list[CacheEntryClaim]:
        matched: list[CacheEntryClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_claims(store: CacheEntryClaimStore, query: CacheEntryClaimQuery) -> list[CacheEntryClaim]:
    return query.apply(store.list())


class CacheEntryClaimFactor(Protocol):
    """One step of the cache entry claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CacheEntryClaim, value: float) -> float: ...


@dataclass
class TitleCacheEntryClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: CacheEntryClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapCacheEntryClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CacheEntryClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CacheEntryClaimUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: CacheEntryClaim, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class CacheEntryClaimEngine:
    """Runs the cache entry claim steps in order and keeps a trace of each."""

    steps: list[CacheEntryClaimFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CacheEntryClaim) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CacheEntryClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_cache_entry_claim_engine() -> CacheEntryClaimEngine:
    return CacheEntryClaimEngine(
        steps=[TitleCacheEntryClaimAdjuster(factors={"south": 0.75, "east": 1.22}), CapCacheEntryClaimAdjuster(cap=43901.0), CacheEntryClaimUpdatedAtOffsetAdjuster(weight=1.81)],
        trace=[],
        floor=1.3,
        ceiling=87023.7,
    )


def cache_entry_claim_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_cache_entry_claim_code(code: str) -> str:
    """Puts a cache entry claim code in its canonical CEC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CEC-"):
        return clean
    return f"CEC-{clean.replace(' ', '-')}"


def probe_cache_entry_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cache-entry-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_query_plan_notices_for_claim(items: list[QueryPlanNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_cache_entry_claims_from_notice(items: list[QueryPlanNotice]) -> list[CacheEntryClaim]:
    out: list[CacheEntryClaim] = []
    for item in items:
        derived = new_cache_entry_claim(item.code + "-draft", item.label())
        out.append(derived)
    return out


def allocate_cache_entry_claim(item: CacheEntryClaim) -> str:
    return normalize_query_plan_tier_code(item.code)
