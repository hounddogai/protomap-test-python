"""Primary join path reviews: the record, its validation rules, stores, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.baseline.dimension_baseline import (
    DimensionBaseline,
    dimension_baseline_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PrimaryJoinPathReviewStatus(StrEnum):
    """Where a primary join path review is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryJoinPathReview:
    """A primary join path review as the join path team keeps it."""

    code: str
    title: str
    updated_at: int
    sample_rate: float
    description: str
    archived: bool
    score: float
    cost: float
    minimum: float
    drift: float
    status: PrimaryJoinPathReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryJoinPathReviewStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryJoinPathReviewStatus) -> bool:
        match self.status:
            case PrimaryJoinPathReviewStatus.OPEN:
                match next_:
                    case PrimaryJoinPathReviewStatus.RESOLVED | PrimaryJoinPathReviewStatus.REOPENED:
                        return True
                return False
            case PrimaryJoinPathReviewStatus.IN_REVIEW:
                return next_ == PrimaryJoinPathReviewStatus.RESOLVED or next_ == PrimaryJoinPathReviewStatus.ARCHIVED
            case PrimaryJoinPathReviewStatus.RESOLVED:
                match next_:
                    case PrimaryJoinPathReviewStatus.REOPENED | PrimaryJoinPathReviewStatus.ARCHIVED:
                        return True
                return False
            case PrimaryJoinPathReviewStatus.REOPENED:
                return next_ == PrimaryJoinPathReviewStatus.ARCHIVED
        return False

    def move_to(self, next_: PrimaryJoinPathReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary join path review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_total(self) -> float:
        return round(self.cost * self.minimum, 2)

    def copy(self) -> PrimaryJoinPathReview:
        return PrimaryJoinPathReview(
            code=self.code,
            title=self.title,
            updated_at=self.updated_at,
            sample_rate=self.sample_rate,
            description=self.description,
            archived=self.archived,
            score=self.score,
            cost=self.cost,
            minimum=self.minimum,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_join_path_review(code: str, title: str) -> PrimaryJoinPathReview:
    """Starts a primary join path review in status open."""
    return PrimaryJoinPathReview(
        code=code,
        title=title,
        updated_at=0,
        sample_rate=0.0,
        description="",
        archived=False,
        score=0.0,
        cost=0.0,
        minimum=0.0,
        drift=0.0,
        status=PrimaryJoinPathReviewStatus.OPEN,
    )


class PrimaryJoinPathReviewRule(Protocol):
    """A rule a primary join path review must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryJoinPathReview) -> list[str]: ...


@dataclass
class PrimaryJoinPathReviewArchivedGuardRule:
    limit: int

    def check(self, item: PrimaryJoinPathReview) -> list[str]:
        if item.archived and item.updated_at > self.limit:
            return [f"updated at {item.updated_at} exceeds {self.limit} while archived"]
        return []


@dataclass
class PrimaryJoinPathReviewCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryJoinPathReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryJoinPathReviewSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryJoinPathReview) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryJoinPathReviewCostRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryJoinPathReview) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class PrimaryJoinPathReviewValidator:
    """Runs every rule of a primary join path review."""

    rules: list[PrimaryJoinPathReviewRule]

    def validate(self, item: PrimaryJoinPathReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryJoinPathReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryJoinPathReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_join_path_review_validator() -> PrimaryJoinPathReviewValidator:
    return PrimaryJoinPathReviewValidator(
        rules=[PrimaryJoinPathReviewArchivedGuardRule(limit=16), PrimaryJoinPathReviewCodePrefixRule(prefix="Q"), PrimaryJoinPathReviewSampleRateRangeRule(min=8.7, max=2149.8), PrimaryJoinPathReviewCostRangeRule(min=3.4, max=93.7)],
    )


class PrimaryJoinPathReviewStore(Protocol):
    """Keeps primary join path reviews by code."""

    def find(self, code: str) -> PrimaryJoinPathReview | None: ...

    def save(self, item: PrimaryJoinPathReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryJoinPathReview]: ...


@dataclass
class MemoryPrimaryJoinPathReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryJoinPathReview]
    order: list[str]

    def find(self, code: str) -> PrimaryJoinPathReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryJoinPathReview) -> None:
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

    def list(self) -> list[PrimaryJoinPathReview]:
        out: list[PrimaryJoinPathReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_join_path_review_store() -> PrimaryJoinPathReviewStore:
    return MemoryPrimaryJoinPathReviewStore(items={}, order=[])


@dataclass
class CachedPrimaryJoinPathReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryJoinPathReviewStore
    entries: dict[str, PrimaryJoinPathReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryJoinPathReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryJoinPathReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryJoinPathReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryJoinPathReview]:
        return self.inner.list()


def new_cached_primary_join_path_review_store(
    inner: MemoryPrimaryJoinPathReviewStore,
    ttl: int,
    clock: Clock,
) -> PrimaryJoinPathReviewStore:
    return CachedPrimaryJoinPathReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryJoinPathReviewQuery:
    """Selects primary join path reviews. Empty fields match all."""

    title: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryJoinPathReview) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryJoinPathReview]) -> list[PrimaryJoinPathReview]:
        matched: list[PrimaryJoinPathReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_join_path_reviews(
    store: PrimaryJoinPathReviewStore,
    query: PrimaryJoinPathReviewQuery,
) -> list[PrimaryJoinPathReview]:
    return query.apply(store.list())


class PrimaryJoinPathReviewModifier(Protocol):
    """One step of the primary join path review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryJoinPathReview, value: float) -> float: ...


@dataclass
class RoundingPrimaryJoinPathReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryJoinPathReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredPrimaryJoinPathReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryJoinPathReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedPrimaryJoinPathReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryJoinPathReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentPrimaryJoinPathReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryJoinPathReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryJoinPathReviewEngine:
    """Runs the primary join path review steps in order and keeps a trace of each."""

    steps: list[PrimaryJoinPathReviewModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryJoinPathReview) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[PrimaryJoinPathReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_join_path_review_engine(flags: Registry) -> PrimaryJoinPathReviewEngine:
    return PrimaryJoinPathReviewEngine(
        steps=[RoundingPrimaryJoinPathReviewAdjuster(step=0.1), TieredPrimaryJoinPathReviewAdjuster(bounds=[79.0, 5844.0, 8179.0, 8812.0], rates=[0.85, 1.15, 0.85, 1.07]), FlaggedPrimaryJoinPathReviewAdjuster(flags=flags, flag="primary-join-path-review-scheduled", percent=4.9), PercentPrimaryJoinPathReviewAdjuster(percent=-5.4)],
        trace=[],
        floor=2.6,
        ceiling=46666.3,
    )


def primary_join_path_review_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_primary_join_path_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-join-path-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_dimension_baselines_for_review(items: list[DimensionBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_primary_join_path_reviews_from_baseline(items: list[DimensionBaseline]) -> list[PrimaryJoinPathReview]:
    out: list[PrimaryJoinPathReview] = []
    for item in items:
        derived = new_primary_join_path_review(item.code + "-draft", item.label())
        out.append(derived)
    return out


def normalize_primary_join_path_review(item: PrimaryJoinPathReview) -> float:
    return dimension_baseline_weight(8, True)
