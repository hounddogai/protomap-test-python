"""Retention reviews: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RetentionReviewStatus(StrEnum):
    """Where a retention review is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RetentionReview:
    """The record of a retention review and its current status."""

    code: str
    title: str
    version: int
    maximum: float
    channel: str
    updated_at: int
    minimum: float
    status: RetentionReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionReviewStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RetentionReviewStatus) -> bool:
        match self.status:
            case RetentionReviewStatus.NEW:
                return next_ == RetentionReviewStatus.RUNNING
            case RetentionReviewStatus.QUEUED:
                return next_ == RetentionReviewStatus.RUNNING or next_ == RetentionReviewStatus.DONE
            case RetentionReviewStatus.RUNNING:
                match next_:
                    case RetentionReviewStatus.DONE:
                        return True
                return False
            case RetentionReviewStatus.DONE:
                match next_:
                    case RetentionReviewStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RetentionReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_value(self) -> float:
        return round(self.minimum - self.maximum, 2)

    def copy(self) -> RetentionReview:
        return RetentionReview(
            code=self.code,
            title=self.title,
            version=self.version,
            maximum=self.maximum,
            channel=self.channel,
            updated_at=self.updated_at,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_retention_review(code: str, title: str) -> RetentionReview:
    """Starts a retention review in status new."""
    return RetentionReview(
        code=code,
        title=title,
        version=0,
        maximum=0.0,
        channel="",
        updated_at=0,
        minimum=0.0,
        status=RetentionReviewStatus.NEW,
    )


class RetentionReviewRule(Protocol):
    """A rule a retention review must pass. Check returns its problems, or none."""

    def check(self, item: RetentionReview) -> list[str]: ...


@dataclass
class RetentionReviewChannelLengthRule:
    max_length: int

    def check(self, item: RetentionReview) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionReviewCodePrefixRule:
    prefix: str

    def check(self, item: RetentionReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RetentionReviewVersionRangeRule:
    min: int
    max: int

    def check(self, item: RetentionReview) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class RetentionReviewValidator:
    """Runs every rule of a retention review."""

    rules: list[RetentionReviewRule]

    def validate(self, item: RetentionReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RetentionReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RetentionReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_retention_review_validator() -> RetentionReviewValidator:
    return RetentionReviewValidator(
        rules=[RetentionReviewChannelLengthRule(max_length=1000), RetentionReviewCodePrefixRule(prefix="Q"), RetentionReviewVersionRangeRule(min=120, max=3600)],
    )


class RetentionReviewStore(Protocol):
    """Keeps retention reviews by code."""

    def find(self, code: str) -> RetentionReview | None: ...

    def save(self, item: RetentionReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RetentionReview]: ...


@dataclass
class MemoryRetentionReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RetentionReview]
    order: list[str]

    def find(self, code: str) -> RetentionReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RetentionReview) -> None:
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

    def list(self) -> list[RetentionReview]:
        out: list[RetentionReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_retention_review_store() -> RetentionReviewStore:
    return MemoryRetentionReviewStore(items={}, order=[])


@dataclass
class CachedRetentionReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRetentionReviewStore
    entries: dict[str, RetentionReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RetentionReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RetentionReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RetentionReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RetentionReview]:
        return self.inner.list()


def new_cached_retention_review_store(
    inner: MemoryRetentionReviewStore,
    ttl: int,
    clock: Clock,
) -> RetentionReviewStore:
    return CachedRetentionReviewStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RetentionReviewQuery:
    """Selects retention reviews. Empty fields match all."""

    channel: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: RetentionReview) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RetentionReview]) -> list[RetentionReview]:
        matched: list[RetentionReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_retention_reviews(store: RetentionReviewStore, query: RetentionReviewQuery) -> list[RetentionReview]:
    return query.apply(store.list())


class RetentionReviewStep(Protocol):
    """One step of the retention review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RetentionReview, value: float) -> float: ...


@dataclass
class ChannelRetentionReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: RetentionReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentRetentionReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RetentionReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRetentionReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RetentionReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingRetentionReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RetentionReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapRetentionReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RetentionReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumRetentionReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RetentionReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RetentionReviewEngine:
    """Runs the retention review steps in order and keeps a trace of each."""

    steps: list[RetentionReviewStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RetentionReview) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RetentionReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_retention_review_engine() -> RetentionReviewEngine:
    return RetentionReviewEngine(
        steps=[ChannelRetentionReviewAdjuster(factors={"west": 1.11, "east": 0.93, "south": 0.94}), PercentRetentionReviewAdjuster(percent=8.2), TieredRetentionReviewAdjuster(bounds=[30.0, 8797.0], rates=[1.13, 1.17]), RoundingRetentionReviewAdjuster(step=1.0), CapRetentionReviewAdjuster(cap=39105.0), MinimumRetentionReviewAdjuster(minimum=49.4)],
        trace=[],
        floor=1.6,
        ceiling=3618.5,
    )


@dataclass
class RetentionReviewView:
    """How screens and exports show a retention review."""

    code: str
    title: str
    version: str
    maximum: str
    channel: str
    updated_at: str
    minimum_text: str
    status_label: str


def to_retention_review_view(item: RetentionReview) -> RetentionReviewView:
    return RetentionReviewView(
        code=item.code,
        title=item.title,
        version=str(item.version),
        maximum=format(item.maximum, ".2f"),
        channel=truncate(item.channel, 120),
        updated_at=str(item.updated_at),
        minimum_text=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_retention_review_views(items: list[RetentionReview]) -> list[RetentionReviewView]:
    views: list[RetentionReviewView] = []
    for item in items:
        views.append(to_retention_review_view(item))
    return views


def sum_retention_review_view(view: RetentionReviewView) -> float:
    parsed_version = int(view.version)
    parsed_maximum = float(view.maximum)
    parsed_updated_at = int(view.updated_at)
    return float(parsed_version) + parsed_maximum + float(parsed_updated_at)


@dataclass
class RetentionReviewCoordinator:
    """Moves retention reviews through their life cycle and keeps a journal of what it did."""

    store: RetentionReviewStore
    validator: RetentionReviewValidator
    clock: Clock
    journal: list[str]
    engine: RetentionReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention review {code} not found")
        self.validator.require_valid(item)
        item.move_to(RetentionReviewStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RetentionReviewStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention review {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_retention_review_coordinator(store: RetentionReviewStore, clock: Clock) -> RetentionReviewCoordinator:
    return RetentionReviewCoordinator(
        store=store,
        validator=default_retention_review_validator(),
        clock=clock,
        journal=[],
        engine=default_retention_review_engine(),
    )


def probe_retention_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("retention-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def retention_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60
