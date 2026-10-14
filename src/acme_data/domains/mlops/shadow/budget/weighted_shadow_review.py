"""Weighted shadow reviews: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class WeightedShadowReviewStatus(StrEnum):
    """Where a weighted shadow review is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class WeightedShadowReview:
    """A weighted shadow review as the shadow team keeps it."""

    code: str
    title: str
    expires_at: int
    job_id: str
    duration_minutes: int
    grace_days: int
    status: WeightedShadowReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedShadowReviewStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: WeightedShadowReviewStatus) -> bool:
        match self.status:
            case WeightedShadowReviewStatus.PROPOSED:
                return next_ == WeightedShadowReviewStatus.REJECTED or next_ == WeightedShadowReviewStatus.WITHDRAWN
            case WeightedShadowReviewStatus.APPROVED:
                match next_:
                    case WeightedShadowReviewStatus.REJECTED:
                        return True
                return False
            case WeightedShadowReviewStatus.REJECTED:
                return next_ == WeightedShadowReviewStatus.WITHDRAWN
        return False

    def move_to(self, next_: WeightedShadowReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted shadow review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_load(self) -> float:
        return round(float(self.duration_minutes) * float(self.grace_days), 2)

    def copy(self) -> WeightedShadowReview:
        return WeightedShadowReview(
            code=self.code,
            title=self.title,
            expires_at=self.expires_at,
            job_id=self.job_id,
            duration_minutes=self.duration_minutes,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_shadow_review(code: str, title: str) -> WeightedShadowReview:
    """Starts a weighted shadow review in status proposed."""
    return WeightedShadowReview(
        code=code,
        title=title,
        expires_at=0,
        job_id="",
        duration_minutes=0,
        grace_days=0,
        status=WeightedShadowReviewStatus.PROPOSED,
    )


class WeightedShadowReviewRule(Protocol):
    """A rule a weighted shadow review must pass. Check returns its problems, or none."""

    def check(self, item: WeightedShadowReview) -> list[str]: ...


@dataclass
class WeightedShadowReviewDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: WeightedShadowReview) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class WeightedShadowReviewGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: WeightedShadowReview) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedShadowReviewCodeLengthRule:
    max_length: int

    def check(self, item: WeightedShadowReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedShadowReviewTitleLengthRule:
    max_length: int

    def check(self, item: WeightedShadowReview) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedShadowReviewRequiredJobIdRule:
    message: str

    def check(self, item: WeightedShadowReview) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedShadowReviewValidator:
    """Runs every rule of a weighted shadow review."""

    rules: list[WeightedShadowReviewRule]

    def validate(self, item: WeightedShadowReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedShadowReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedShadowReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_shadow_review_validator() -> WeightedShadowReviewValidator:
    return WeightedShadowReviewValidator(
        rules=[WeightedShadowReviewDurationMinutesRangeRule(min=120, max=1000), WeightedShadowReviewGraceDaysRangeRule(min=80, max=86400), WeightedShadowReviewCodeLengthRule(max_length=86400), WeightedShadowReviewTitleLengthRule(max_length=1000), WeightedShadowReviewRequiredJobIdRule(message="weighted shadow review needs an entry")],
    )


class WeightedShadowReviewStore(Protocol):
    """Keeps weighted shadow reviews by code."""

    def find(self, code: str) -> WeightedShadowReview | None: ...

    def save(self, item: WeightedShadowReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedShadowReview]: ...


@dataclass
class MemoryWeightedShadowReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedShadowReview]
    order: list[str]

    def find(self, code: str) -> WeightedShadowReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedShadowReview) -> None:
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

    def list(self) -> list[WeightedShadowReview]:
        out: list[WeightedShadowReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_shadow_review_store() -> WeightedShadowReviewStore:
    return MemoryWeightedShadowReviewStore(items={}, order=[])


@dataclass
class CachedWeightedShadowReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedShadowReviewStore
    entries: dict[str, WeightedShadowReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedShadowReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedShadowReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedShadowReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedShadowReview]:
        return self.inner.list()


def new_cached_weighted_shadow_review_store(
    inner: MemoryWeightedShadowReviewStore,
    ttl: int,
    clock: Clock,
) -> WeightedShadowReviewStore:
    return CachedWeightedShadowReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedShadowReviewQuery:
    """Selects weighted shadow reviews. Empty fields match all."""

    title: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedShadowReview) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedShadowReview]) -> list[WeightedShadowReview]:
        matched: list[WeightedShadowReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_shadow_reviews(
    store: WeightedShadowReviewStore,
    query: WeightedShadowReviewQuery,
) -> list[WeightedShadowReview]:
    return query.apply(store.list())


class WeightedShadowReviewFactor(Protocol):
    """One step of the weighted shadow review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedShadowReview, value: float) -> float: ...


@dataclass
class PercentWeightedShadowReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedShadowReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedWeightedShadowReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedShadowReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedShadowReviewDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: WeightedShadowReview, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class WeightedShadowReviewEngine:
    """Runs the weighted shadow review steps in order and keeps a trace of each."""

    steps: list[WeightedShadowReviewFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedShadowReview) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedShadowReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_shadow_review_engine(flags: Registry) -> WeightedShadowReviewEngine:
    return WeightedShadowReviewEngine(
        steps=[PercentWeightedShadowReviewAdjuster(percent=-8.6), FlaggedWeightedShadowReviewAdjuster(flags=flags, flag="weighted-shadow-review-default", percent=4.7), WeightedShadowReviewDurationMinutesOffsetAdjuster(weight=1.64)],
        trace=[],
        floor=4.5,
        ceiling=28680.7,
    )


def classify_weighted_shadow_review(score: float) -> str:
    """Names the band a weighted shadow review score falls in."""
    if score < 5.4:
        return "critical"
    if score < 62.3:
        return "elevated"
    return "low"


def merge_weighted_shadow_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
