"""Strict measure reviews: the record, its validation rules, stores, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.cycle.cache_entry_review import classify_cache_entry_review
from acme_data.domains.semantic.cache_entry.cycle.weighted_cache_entry_allocation import (
    WeightedCacheEntryAllocation,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class StrictMeasureReviewStatus(StrEnum):
    """Where a strict measure review is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class StrictMeasureReview:
    """One strict measure review, with what the planners need to act on it."""

    code: str
    title: str
    capacity: int
    region: str
    source: str
    currency: str
    status: StrictMeasureReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictMeasureReviewStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: StrictMeasureReviewStatus) -> bool:
        match self.status:
            case StrictMeasureReviewStatus.PROPOSED:
                return next_ == StrictMeasureReviewStatus.REJECTED
            case StrictMeasureReviewStatus.APPROVED:
                return next_ == StrictMeasureReviewStatus.REJECTED
            case StrictMeasureReviewStatus.REJECTED:
                match next_:
                    case StrictMeasureReviewStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: StrictMeasureReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict measure review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return float(self.capacity)

    def copy(self) -> StrictMeasureReview:
        return StrictMeasureReview(
            code=self.code,
            title=self.title,
            capacity=self.capacity,
            region=self.region,
            source=self.source,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_strict_measure_review(code: str, title: str) -> StrictMeasureReview:
    """Starts a strict measure review in status proposed."""
    return StrictMeasureReview(
        code=code,
        title=title,
        capacity=0,
        region="",
        source="",
        currency="",
        status=StrictMeasureReviewStatus.PROPOSED,
    )


class StrictMeasureReviewRule(Protocol):
    """A rule a strict measure review must pass. Check returns its problems, or none."""

    def check(self, item: StrictMeasureReview) -> list[str]: ...


@dataclass
class StrictMeasureReviewSourceLengthRule:
    max_length: int

    def check(self, item: StrictMeasureReview) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictMeasureReviewRegionLengthRule:
    max_length: int

    def check(self, item: StrictMeasureReview) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictMeasureReviewCodePrefixRule:
    prefix: str

    def check(self, item: StrictMeasureReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictMeasureReviewRequiredCodeRule:
    message: str

    def check(self, item: StrictMeasureReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictMeasureReviewTitleLengthRule:
    max_length: int

    def check(self, item: StrictMeasureReview) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictMeasureReviewAllowedTitleRule:
    allowed: list[str]

    def check(self, item: StrictMeasureReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is expired"]
        return []


@dataclass
class StrictMeasureReviewValidator:
    """Runs every rule of a strict measure review."""

    rules: list[StrictMeasureReviewRule]

    def validate(self, item: StrictMeasureReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictMeasureReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictMeasureReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_measure_review_validator() -> StrictMeasureReviewValidator:
    return StrictMeasureReviewValidator(
        rules=[StrictMeasureReviewSourceLengthRule(max_length=64), StrictMeasureReviewRegionLengthRule(max_length=86400), StrictMeasureReviewCodePrefixRule(prefix="OPS"), StrictMeasureReviewRequiredCodeRule(message="strict measure review needs an entry"), StrictMeasureReviewTitleLengthRule(max_length=32), StrictMeasureReviewAllowedTitleRule(allowed=["lenient"])],
    )


class StrictMeasureReviewStore(Protocol):
    """Keeps strict measure reviews by code."""

    def find(self, code: str) -> StrictMeasureReview | None: ...

    def save(self, item: StrictMeasureReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictMeasureReview]: ...


@dataclass
class MemoryStrictMeasureReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictMeasureReview]
    order: list[str]

    def find(self, code: str) -> StrictMeasureReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictMeasureReview) -> None:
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

    def list(self) -> list[StrictMeasureReview]:
        out: list[StrictMeasureReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_measure_review_store() -> StrictMeasureReviewStore:
    return MemoryStrictMeasureReviewStore(items={}, order=[])


@dataclass
class CachedStrictMeasureReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictMeasureReviewStore
    entries: dict[str, StrictMeasureReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictMeasureReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictMeasureReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictMeasureReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictMeasureReview]:
        return self.inner.list()


def new_cached_strict_measure_review_store(
    inner: MemoryStrictMeasureReviewStore,
    ttl: int,
    clock: Clock,
) -> StrictMeasureReviewStore:
    return CachedStrictMeasureReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictMeasureReviewQuery:
    """Selects strict measure reviews. Empty fields match all."""

    region: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictMeasureReview) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictMeasureReview]) -> list[StrictMeasureReview]:
        matched: list[StrictMeasureReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_measure_reviews(
    store: StrictMeasureReviewStore,
    query: StrictMeasureReviewQuery,
) -> list[StrictMeasureReview]:
    return query.apply(store.list())


class StrictMeasureReviewStep(Protocol):
    """One step of the strict measure review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictMeasureReview, value: float) -> float: ...


@dataclass
class TieredStrictMeasureReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictMeasureReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumStrictMeasureReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictMeasureReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedStrictMeasureReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictMeasureReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapStrictMeasureReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictMeasureReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionStrictMeasureReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: StrictMeasureReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StrictMeasureReviewEngine:
    """Runs the strict measure review steps in order and keeps a trace of each."""

    steps: list[StrictMeasureReviewStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictMeasureReview) -> float:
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

    def evaluate_all(self, items: list[StrictMeasureReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_measure_review_engine(flags: Registry) -> StrictMeasureReviewEngine:
    return StrictMeasureReviewEngine(
        steps=[TieredStrictMeasureReviewAdjuster(bounds=[1358.0, 2279.0, 7160.0, 8923.0], rates=[1.12, 0.93, 1.18, 0.82]), MinimumStrictMeasureReviewAdjuster(minimum=23.7), FlaggedStrictMeasureReviewAdjuster(flags=flags, flag="strict-measure-review-fallback", percent=-3.5), CapStrictMeasureReviewAdjuster(cap=16400.0), RegionStrictMeasureReviewAdjuster(factors={"retail": 0.83, "west": 1.07, "east": 1.15})],
        trace=[],
        floor=0.1,
        ceiling=70733.3,
    )


def normalize_strict_measure_review_code(code: str) -> str:
    """Puts a strict measure review code in its canonical SMR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SMR-"):
        return clean
    return f"SMR-{clean.replace(' ', '-')}"


def strict_measure_review_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def strict_measure_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 42387.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 42387.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_strict_measure_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-measure-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_weighted_cache_entry_allocations_for_review(
    items: list[WeightedCacheEntryAllocation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_strict_measure_reviews_from_allocation(
    items: list[WeightedCacheEntryAllocation],
) -> list[StrictMeasureReview]:
    out: list[StrictMeasureReview] = []
    for item in items:
        derived = new_strict_measure_review(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def reconcile_strict_measure_review(item: StrictMeasureReview) -> str:
    return classify_cache_entry_review(item.measured_value())
