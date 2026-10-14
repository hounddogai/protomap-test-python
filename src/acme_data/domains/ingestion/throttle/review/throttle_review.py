"""Throttle reviews: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ThrottleReviewStatus(StrEnum):
    """Where a throttle review is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ThrottleReview:
    """A throttle review. Its code is unique within a tenant."""

    code: str
    name: str
    maximum: float
    feature_name: str
    threshold: float
    channel: str
    created_at: int
    active: bool
    expires_at: int
    ends_at: int
    batch_size: int
    status: ThrottleReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleReviewStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ThrottleReviewStatus) -> bool:
        match self.status:
            case ThrottleReviewStatus.CREATED:
                match next_:
                    case ThrottleReviewStatus.RETIRED:
                        return True
                return False
            case ThrottleReviewStatus.VALIDATED:
                match next_:
                    case ThrottleReviewStatus.PUBLISHED | ThrottleReviewStatus.RETIRED:
                        return True
                return False
            case ThrottleReviewStatus.PUBLISHED:
                return next_ == ThrottleReviewStatus.RETIRED
        return False

    def move_to(self, next_: ThrottleReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'throttle review'} {self.code}"

    def effective_exposure(self) -> float:
        return round(self.threshold * float(self.ends_at), 2)

    def copy(self) -> ThrottleReview:
        return ThrottleReview(
            code=self.code,
            name=self.name,
            maximum=self.maximum,
            feature_name=self.feature_name,
            threshold=self.threshold,
            channel=self.channel,
            created_at=self.created_at,
            active=self.active,
            expires_at=self.expires_at,
            ends_at=self.ends_at,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_throttle_review(code: str, name: str) -> ThrottleReview:
    """Starts a throttle review in status created."""
    return ThrottleReview(
        code=code,
        name=name,
        maximum=0.0,
        feature_name="",
        threshold=0.0,
        channel="",
        created_at=0,
        active=False,
        expires_at=0,
        ends_at=0,
        batch_size=0,
        status=ThrottleReviewStatus.CREATED,
    )


class ThrottleReviewRule(Protocol):
    """A rule a throttle review must pass. Check returns its problems, or none."""

    def check(self, item: ThrottleReview) -> list[str]: ...


@dataclass
class ThrottleReviewChannelLengthRule:
    max_length: int

    def check(self, item: ThrottleReview) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleReviewFeatureNameLengthRule:
    max_length: int

    def check(self, item: ThrottleReview) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleReviewCodeLengthRule:
    max_length: int

    def check(self, item: ThrottleReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleReviewRequiredCodeRule:
    message: str

    def check(self, item: ThrottleReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleReviewValidator:
    """Runs every rule of a throttle review."""

    rules: list[ThrottleReviewRule]

    def validate(self, item: ThrottleReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ThrottleReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottleReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_review_validator() -> ThrottleReviewValidator:
    return ThrottleReviewValidator(
        rules=[ThrottleReviewChannelLengthRule(max_length=80), ThrottleReviewFeatureNameLengthRule(max_length=1000), ThrottleReviewCodeLengthRule(max_length=32), ThrottleReviewRequiredCodeRule(message="throttle review needs an entry")],
    )


class ThrottleReviewStore(Protocol):
    """Keeps throttle reviews by code."""

    def find(self, code: str) -> ThrottleReview | None: ...

    def save(self, item: ThrottleReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ThrottleReview]: ...


@dataclass
class MemoryThrottleReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ThrottleReview]
    order: list[str]

    def find(self, code: str) -> ThrottleReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ThrottleReview) -> None:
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

    def list(self) -> list[ThrottleReview]:
        out: list[ThrottleReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_throttle_review_store() -> ThrottleReviewStore:
    return MemoryThrottleReviewStore(items={}, order=[])


@dataclass
class CachedThrottleReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryThrottleReviewStore
    entries: dict[str, ThrottleReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ThrottleReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ThrottleReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ThrottleReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ThrottleReview]:
        return self.inner.list()


def new_cached_throttle_review_store(
    inner: MemoryThrottleReviewStore,
    ttl: int,
    clock: Clock,
) -> ThrottleReviewStore:
    return CachedThrottleReviewStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ThrottleReviewQuery:
    """Selects throttle reviews. Empty fields match all."""

    channel: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ThrottleReview) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ThrottleReview]) -> list[ThrottleReview]:
        matched: list[ThrottleReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_throttle_reviews(store: ThrottleReviewStore, query: ThrottleReviewQuery) -> list[ThrottleReview]:
    return query.apply(store.list())


@dataclass
class ThrottleReviewView:
    """How screens and exports show a throttle review."""

    code: str
    name: str
    maximum_text: str
    feature_name: str
    threshold_text: str
    channel: str
    created_at: str
    active_text: str
    expires_at: str
    ends_at: str
    batch_size_text: str
    status_label: str


def to_throttle_review_view(item: ThrottleReview) -> ThrottleReviewView:
    return ThrottleReviewView(
        code=item.code,
        name=item.name,
        maximum_text=format(item.maximum, ".2f"),
        feature_name=item.feature_name,
        threshold_text=format(item.threshold, ".2f"),
        channel=item.channel,
        created_at=str(item.created_at),
        active_text=f"{item.active}",
        expires_at=str(item.expires_at),
        ends_at=str(item.ends_at),
        batch_size_text=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_throttle_review_views(items: list[ThrottleReview]) -> list[ThrottleReviewView]:
    views: list[ThrottleReviewView] = []
    for item in items:
        views.append(to_throttle_review_view(item))
    return views


def sum_throttle_review_view(view: ThrottleReviewView) -> float:
    parsed_maximum = float(view.maximum_text)
    parsed_threshold = float(view.threshold_text)
    parsed_created_at = int(view.created_at)
    return parsed_maximum + parsed_threshold + float(parsed_created_at)


def probe_throttle_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("throttle-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def throttle_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def classify_throttle_review(score: float) -> str:
    """Names the band a throttle review score falls in."""
    if score < 11.4:
        return "elevated"
    if score < 48.8:
        return "high"
    if score < 62.9:
        return "watch"
    if score < 86.9:
        return "critical"
    return "low"
