"""Parameter reviews: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ParameterReviewStatus(StrEnum):
    """Where a parameter review is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ParameterReview:
    """A parameter review as the parameter team keeps it."""

    code: str
    title: str
    approved: bool
    minimum: float
    ratio: float
    status: ParameterReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterReviewStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ParameterReviewStatus) -> bool:
        match self.status:
            case ParameterReviewStatus.REQUESTED:
                match next_:
                    case ParameterReviewStatus.GRANTED | ParameterReviewStatus.EXPIRED:
                        return True
                return False
            case ParameterReviewStatus.GRANTED:
                match next_:
                    case ParameterReviewStatus.REVOKED | ParameterReviewStatus.EXPIRED:
                        return True
                return False
            case ParameterReviewStatus.REVOKED:
                match next_:
                    case ParameterReviewStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ParameterReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_exposure(self) -> float:
        return round(self.ratio + self.minimum, 2)

    def copy(self) -> ParameterReview:
        return ParameterReview(
            code=self.code,
            title=self.title,
            approved=self.approved,
            minimum=self.minimum,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_parameter_review(code: str, title: str) -> ParameterReview:
    """Starts a parameter review in status requested."""
    return ParameterReview(
        code=code,
        title=title,
        approved=False,
        minimum=0.0,
        ratio=0.0,
        status=ParameterReviewStatus.REQUESTED,
    )


class ParameterReviewStore(Protocol):
    """Keeps parameter reviews by code."""

    def find(self, code: str) -> ParameterReview | None: ...

    def save(self, item: ParameterReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ParameterReview]: ...


@dataclass
class MemoryParameterReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ParameterReview]
    order: list[str]

    def find(self, code: str) -> ParameterReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ParameterReview) -> None:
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

    def list(self) -> list[ParameterReview]:
        out: list[ParameterReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_parameter_review_store() -> ParameterReviewStore:
    return MemoryParameterReviewStore(items={}, order=[])


@dataclass
class CachedParameterReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryParameterReviewStore
    entries: dict[str, ParameterReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ParameterReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ParameterReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ParameterReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ParameterReview]:
        return self.inner.list()


def new_cached_parameter_review_store(
    inner: MemoryParameterReviewStore,
    ttl: int,
    clock: Clock,
) -> ParameterReviewStore:
    return CachedParameterReviewStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ParameterReviewQuery:
    """Selects parameter reviews. Empty fields match all."""

    title: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ParameterReview) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ParameterReview]) -> list[ParameterReview]:
        matched: list[ParameterReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_parameter_reviews(store: ParameterReviewStore, query: ParameterReviewQuery) -> list[ParameterReview]:
    return query.apply(store.list())


class ParameterReviewFactor(Protocol):
    """One step of the parameter review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ParameterReview, value: float) -> float: ...


@dataclass
class TieredParameterReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ParameterReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumParameterReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ParameterReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentParameterReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ParameterReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedParameterReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ParameterReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingParameterReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ParameterReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapParameterReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ParameterReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ParameterReviewEngine:
    """Runs the parameter review steps in order and keeps a trace of each."""

    steps: list[ParameterReviewFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ParameterReview) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[ParameterReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_parameter_review_engine(flags: Registry) -> ParameterReviewEngine:
    return ParameterReviewEngine(
        steps=[TieredParameterReviewAdjuster(bounds=[264.0, 8269.0, 8970.0], rates=[1.06, 0.88, 0.9]), MinimumParameterReviewAdjuster(minimum=15.9), PercentParameterReviewAdjuster(percent=-22.1), FlaggedParameterReviewAdjuster(flags=flags, flag="parameter-review-default", percent=5.0), RoundingParameterReviewAdjuster(step=1.0), CapParameterReviewAdjuster(cap=28794.0)],
        trace=[],
        floor=1.1,
        ceiling=68418.0,
    )


def classify_parameter_review(score: float) -> str:
    """Names the band a parameter review score falls in."""
    if score < 40.5:
        return "critical"
    if score < 94.4:
        return "medium"
    return "watch"


def probe_parameter_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("parameter-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
