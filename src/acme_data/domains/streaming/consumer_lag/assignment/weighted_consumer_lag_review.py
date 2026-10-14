"""Weighted consumer lag reviews: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class WeightedConsumerLagReviewStatus(StrEnum):
    """Where a weighted consumer lag review is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WeightedConsumerLagReview:
    """One weighted consumer lag review, with what the planners need to act on it."""

    code: str
    title: str
    minimum: float
    ceiling: float
    quantity: int
    amount: float
    margin: float
    watermark: int
    region: str
    expires_at: int
    status: WeightedConsumerLagReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedConsumerLagReviewStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WeightedConsumerLagReviewStatus) -> bool:
        match self.status:
            case WeightedConsumerLagReviewStatus.PLANNED:
                return next_ == WeightedConsumerLagReviewStatus.CANCELLED
            case WeightedConsumerLagReviewStatus.SCHEDULED:
                match next_:
                    case WeightedConsumerLagReviewStatus.IN_PROGRESS | WeightedConsumerLagReviewStatus.CANCELLED:
                        return True
                return False
            case WeightedConsumerLagReviewStatus.IN_PROGRESS:
                match next_:
                    case WeightedConsumerLagReviewStatus.CANCELLED:
                        return True
                return False
            case WeightedConsumerLagReviewStatus.COMPLETED:
                return next_ == WeightedConsumerLagReviewStatus.CANCELLED
        return False

    def move_to(self, next_: WeightedConsumerLagReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted consumer lag review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'weighted consumer lag review'} {self.code}"

    def projected_volume(self) -> float:
        return round(self.margin * float(self.expires_at), 2)

    def copy(self) -> WeightedConsumerLagReview:
        return WeightedConsumerLagReview(
            code=self.code,
            title=self.title,
            minimum=self.minimum,
            ceiling=self.ceiling,
            quantity=self.quantity,
            amount=self.amount,
            margin=self.margin,
            watermark=self.watermark,
            region=self.region,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_weighted_consumer_lag_review(code: str, title: str) -> WeightedConsumerLagReview:
    """Starts a weighted consumer lag review in status planned."""
    return WeightedConsumerLagReview(
        code=code,
        title=title,
        minimum=0.0,
        ceiling=0.0,
        quantity=0,
        amount=0.0,
        margin=0.0,
        watermark=0,
        region="",
        expires_at=0,
        status=WeightedConsumerLagReviewStatus.PLANNED,
    )


class WeightedConsumerLagReviewRule(Protocol):
    """A rule a weighted consumer lag review must pass. Check returns its problems, or none."""

    def check(self, item: WeightedConsumerLagReview) -> list[str]: ...


@dataclass
class WeightedConsumerLagReviewRequiredRegionRule:
    message: str

    def check(self, item: WeightedConsumerLagReview) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedConsumerLagReviewCodeLengthRule:
    max_length: int

    def check(self, item: WeightedConsumerLagReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedConsumerLagReviewAllowedCodeRule:
    allowed: list[str]

    def check(self, item: WeightedConsumerLagReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class WeightedConsumerLagReviewMinimumRangeRule:
    min: float
    max: float

    def check(self, item: WeightedConsumerLagReview) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class WeightedConsumerLagReviewAmountRangeRule:
    min: float
    max: float

    def check(self, item: WeightedConsumerLagReview) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedConsumerLagReviewRegionLengthRule:
    max_length: int

    def check(self, item: WeightedConsumerLagReview) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedConsumerLagReviewValidator:
    """Runs every rule of a weighted consumer lag review."""

    rules: list[WeightedConsumerLagReviewRule]

    def validate(self, item: WeightedConsumerLagReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedConsumerLagReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedConsumerLagReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_consumer_lag_review_validator() -> WeightedConsumerLagReviewValidator:
    return WeightedConsumerLagReviewValidator(
        rules=[WeightedConsumerLagReviewRequiredRegionRule(message="weighted consumer lag review needs a value"), WeightedConsumerLagReviewCodeLengthRule(max_length=255), WeightedConsumerLagReviewAllowedCodeRule(allowed=["rolling", "manual", "global"]), WeightedConsumerLagReviewMinimumRangeRule(min=7.4, max=1286.1), WeightedConsumerLagReviewAmountRangeRule(min=8.7, max=3045.0), WeightedConsumerLagReviewRegionLengthRule(max_length=80)],
    )


class WeightedConsumerLagReviewStore(Protocol):
    """Keeps weighted consumer lag reviews by code."""

    def find(self, code: str) -> WeightedConsumerLagReview | None: ...

    def save(self, item: WeightedConsumerLagReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedConsumerLagReview]: ...


@dataclass
class MemoryWeightedConsumerLagReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedConsumerLagReview]
    order: list[str]

    def find(self, code: str) -> WeightedConsumerLagReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedConsumerLagReview) -> None:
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

    def list(self) -> list[WeightedConsumerLagReview]:
        out: list[WeightedConsumerLagReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_consumer_lag_review_store() -> WeightedConsumerLagReviewStore:
    return MemoryWeightedConsumerLagReviewStore(items={}, order=[])


@dataclass
class CachedWeightedConsumerLagReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedConsumerLagReviewStore
    entries: dict[str, WeightedConsumerLagReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedConsumerLagReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedConsumerLagReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedConsumerLagReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedConsumerLagReview]:
        return self.inner.list()


def new_cached_weighted_consumer_lag_review_store(
    inner: MemoryWeightedConsumerLagReviewStore,
    ttl: int,
    clock: Clock,
) -> WeightedConsumerLagReviewStore:
    return CachedWeightedConsumerLagReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedConsumerLagReviewQuery:
    """Selects weighted consumer lag reviews. Empty fields match all."""

    region: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedConsumerLagReview) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedConsumerLagReview]) -> list[WeightedConsumerLagReview]:
        matched: list[WeightedConsumerLagReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_consumer_lag_reviews(
    store: WeightedConsumerLagReviewStore,
    query: WeightedConsumerLagReviewQuery,
) -> list[WeightedConsumerLagReview]:
    return query.apply(store.list())


class WeightedConsumerLagReviewStep(Protocol):
    """One step of the weighted consumer lag review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedConsumerLagReview, value: float) -> float: ...


@dataclass
class MinimumWeightedConsumerLagReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedConsumerLagReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class WeightedConsumerLagReviewQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: WeightedConsumerLagReview, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class PercentWeightedConsumerLagReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedConsumerLagReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedWeightedConsumerLagReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedConsumerLagReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionWeightedConsumerLagReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: WeightedConsumerLagReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingWeightedConsumerLagReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedConsumerLagReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class WeightedConsumerLagReviewEngine:
    """Runs the weighted consumer lag review steps in order and keeps a trace of each."""

    steps: list[WeightedConsumerLagReviewStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedConsumerLagReview) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[WeightedConsumerLagReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_consumer_lag_review_engine(flags: Registry) -> WeightedConsumerLagReviewEngine:
    return WeightedConsumerLagReviewEngine(
        steps=[MinimumWeightedConsumerLagReviewAdjuster(minimum=6.7), WeightedConsumerLagReviewQuantityOffsetAdjuster(weight=0.13), PercentWeightedConsumerLagReviewAdjuster(percent=9.6), FlaggedWeightedConsumerLagReviewAdjuster(flags=flags, flag="weighted-consumer-lag-review-regional", percent=-7.5), RegionWeightedConsumerLagReviewAdjuster(factors={"north": 1.31}), RoundingWeightedConsumerLagReviewAdjuster(step=1.0)],
        trace=[],
        floor=4.2,
        ceiling=46016.5,
    )


@dataclass
class WeightedConsumerLagReviewCoordinator:
    """Moves weighted consumer lag reviews through their life cycle and keeps a journal of what it did."""

    store: WeightedConsumerLagReviewStore
    validator: WeightedConsumerLagReviewValidator
    clock: Clock
    journal: list[str]
    engine: WeightedConsumerLagReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted consumer lag review {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedConsumerLagReviewStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted consumer lag review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedConsumerLagReviewStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted consumer lag review {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_weighted_consumer_lag_review_coordinator(
    store: WeightedConsumerLagReviewStore,
    clock: Clock,
    flags: Registry,
) -> WeightedConsumerLagReviewCoordinator:
    return WeightedConsumerLagReviewCoordinator(
        store=store,
        validator=default_weighted_consumer_lag_review_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_consumer_lag_review_engine(flags),
    )


def weighted_consumer_lag_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 32578.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 32578.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_weighted_consumer_lag_review(score: float) -> str:
    """Names the band a weighted consumer lag review score falls in."""
    if score < 79.0:
        return "medium"
    if score < 93.1:
        return "high"
    return "minimal"


def weighted_consumer_lag_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60
