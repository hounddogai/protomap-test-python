"""Adaptive throttle reviews: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.throttle_request.rolling_throttle_request import (
    RollingThrottleRequest,
    normalize_rolling_throttle_request_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveThrottleReviewStatus(StrEnum):
    """Where a adaptive throttle review is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AdaptiveThrottleReview:
    """One adaptive throttle review, with what the planners need to act on it."""

    code: str
    name: str
    channel: str
    score: float
    row_count: int
    segment: str
    status: AdaptiveThrottleReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveThrottleReviewStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveThrottleReviewStatus) -> bool:
        match self.status:
            case AdaptiveThrottleReviewStatus.IDLE:
                match next_:
                    case AdaptiveThrottleReviewStatus.READY | AdaptiveThrottleReviewStatus.DRAINING:
                        return True
                return False
            case AdaptiveThrottleReviewStatus.WARMING:
                match next_:
                    case AdaptiveThrottleReviewStatus.READY | AdaptiveThrottleReviewStatus.STOPPED:
                        return True
                return False
            case AdaptiveThrottleReviewStatus.READY:
                match next_:
                    case AdaptiveThrottleReviewStatus.STOPPED:
                        return True
                return False
            case AdaptiveThrottleReviewStatus.DRAINING:
                return next_ == AdaptiveThrottleReviewStatus.STOPPED
        return False

    def move_to(self, next_: AdaptiveThrottleReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive throttle review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'adaptive throttle review'} {self.code}"

    def net_load(self) -> float:
        return round(self.score - float(self.row_count), 2)

    def copy(self) -> AdaptiveThrottleReview:
        return AdaptiveThrottleReview(
            code=self.code,
            name=self.name,
            channel=self.channel,
            score=self.score,
            row_count=self.row_count,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_adaptive_throttle_review(code: str, name: str) -> AdaptiveThrottleReview:
    """Starts a adaptive throttle review in status idle."""
    return AdaptiveThrottleReview(
        code=code,
        name=name,
        channel="",
        score=0.0,
        row_count=0,
        segment="",
        status=AdaptiveThrottleReviewStatus.IDLE,
    )


class AdaptiveThrottleReviewRule(Protocol):
    """A rule a adaptive throttle review must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveThrottleReview) -> list[str]: ...


@dataclass
class AdaptiveThrottleReviewNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveThrottleReview) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveThrottleReviewSegmentLengthRule:
    max_length: int

    def check(self, item: AdaptiveThrottleReview) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveThrottleReviewRequiredNameRule:
    message: str

    def check(self, item: AdaptiveThrottleReview) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveThrottleReviewRowCountRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveThrottleReview) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveThrottleReviewScoreRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveThrottleReview) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveThrottleReviewValidator:
    """Runs every rule of a adaptive throttle review."""

    rules: list[AdaptiveThrottleReviewRule]

    def validate(self, item: AdaptiveThrottleReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveThrottleReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveThrottleReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_throttle_review_validator() -> AdaptiveThrottleReviewValidator:
    return AdaptiveThrottleReviewValidator(
        rules=[AdaptiveThrottleReviewNameLengthRule(max_length=86400), AdaptiveThrottleReviewSegmentLengthRule(max_length=32), AdaptiveThrottleReviewRequiredNameRule(message="adaptive throttle review needs this field"), AdaptiveThrottleReviewRowCountRangeRule(min=64, max=120), AdaptiveThrottleReviewScoreRangeRule(min=9.7, max=2130.0)],
    )


class AdaptiveThrottleReviewStore(Protocol):
    """Keeps adaptive throttle reviews by code."""

    def find(self, code: str) -> AdaptiveThrottleReview | None: ...

    def save(self, item: AdaptiveThrottleReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveThrottleReview]: ...


@dataclass
class MemoryAdaptiveThrottleReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveThrottleReview]
    order: list[str]

    def find(self, code: str) -> AdaptiveThrottleReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveThrottleReview) -> None:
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

    def list(self) -> list[AdaptiveThrottleReview]:
        out: list[AdaptiveThrottleReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_throttle_review_store() -> AdaptiveThrottleReviewStore:
    return MemoryAdaptiveThrottleReviewStore(items={}, order=[])


@dataclass
class CachedAdaptiveThrottleReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveThrottleReviewStore
    entries: dict[str, AdaptiveThrottleReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveThrottleReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveThrottleReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveThrottleReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveThrottleReview]:
        return self.inner.list()


def new_cached_adaptive_throttle_review_store(
    inner: MemoryAdaptiveThrottleReviewStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveThrottleReviewStore:
    return CachedAdaptiveThrottleReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveThrottleReviewQuery:
    """Selects adaptive throttle reviews. Empty fields match all."""

    channel: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveThrottleReview) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveThrottleReview]) -> list[AdaptiveThrottleReview]:
        matched: list[AdaptiveThrottleReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_throttle_reviews(
    store: AdaptiveThrottleReviewStore,
    query: AdaptiveThrottleReviewQuery,
) -> list[AdaptiveThrottleReview]:
    return query.apply(store.list())


class AdaptiveThrottleReviewModifier(Protocol):
    """One step of the adaptive throttle review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveThrottleReview, value: float) -> float: ...


@dataclass
class CapAdaptiveThrottleReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveThrottleReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredAdaptiveThrottleReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveThrottleReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ChannelAdaptiveThrottleReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: AdaptiveThrottleReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedAdaptiveThrottleReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveThrottleReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveThrottleReviewEngine:
    """Runs the adaptive throttle review steps in order and keeps a trace of each."""

    steps: list[AdaptiveThrottleReviewModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveThrottleReview) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveThrottleReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_throttle_review_engine(flags: Registry) -> AdaptiveThrottleReviewEngine:
    return AdaptiveThrottleReviewEngine(
        steps=[CapAdaptiveThrottleReviewAdjuster(cap=5154.0), TieredAdaptiveThrottleReviewAdjuster(bounds=[393.0, 538.0, 999.0, 4439.0], rates=[1.01, 0.98, 0.98, 0.8]), ChannelAdaptiveThrottleReviewAdjuster(factors={"east": 1.04, "central": 0.83, "north": 1.34}), FlaggedAdaptiveThrottleReviewAdjuster(flags=flags, flag="adaptive-throttle-review-legacy", percent=-3.1)],
        trace=[],
        floor=4.3,
        ceiling=54390.9,
    )


@dataclass
class AdaptiveThrottleReviewView:
    """How screens and exports show a adaptive throttle review."""

    code: str
    name: str
    channel: str
    score: str
    row_count: str
    segment_text: str
    status_label: str


def to_adaptive_throttle_review_view(item: AdaptiveThrottleReview) -> AdaptiveThrottleReviewView:
    return AdaptiveThrottleReviewView(
        code=item.code,
        name=item.name,
        channel=item.channel,
        score=format(item.score, ".2f"),
        row_count=str(item.row_count),
        segment_text=truncate(item.segment, 120),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_throttle_review_views(items: list[AdaptiveThrottleReview]) -> list[AdaptiveThrottleReviewView]:
    views: list[AdaptiveThrottleReviewView] = []
    for item in items:
        views.append(to_adaptive_throttle_review_view(item))
    return views


def sum_adaptive_throttle_review_view(view: AdaptiveThrottleReviewView) -> float:
    parsed_score = float(view.score)
    parsed_row_count = int(view.row_count)
    return parsed_score + float(parsed_row_count)


@dataclass
class AdaptiveThrottleReviewReport:
    """Totals of adaptive throttle reviews by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_adaptive_throttle_review_report(
    title: str,
    items: list[AdaptiveThrottleReview],
    clock: Clock,
) -> AdaptiveThrottleReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveThrottleReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveThrottleReviewService:
    """Moves adaptive throttle reviews through their life cycle and keeps a journal of what it did."""

    store: AdaptiveThrottleReviewStore
    validator: AdaptiveThrottleReviewValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveThrottleReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive throttle review {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveThrottleReviewStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive throttle review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveThrottleReviewStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive throttle review {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_adaptive_throttle_review_service(
    store: AdaptiveThrottleReviewStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveThrottleReviewService:
    return AdaptiveThrottleReviewService(
        store=store,
        validator=default_adaptive_throttle_review_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_throttle_review_engine(flags),
    )


def probe_adaptive_throttle_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-throttle-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_throttle_review_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_adaptive_throttle_review(score: float) -> str:
    """Names the band a adaptive throttle review score falls in."""
    if score < 8.2:
        return "elevated"
    if score < 99.3:
        return "low"
    return "watch"


def summarize_rolling_throttle_requests_for_review(items: list[RollingThrottleRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_adaptive_throttle_reviews_from_request(
    items: list[RollingThrottleRequest],
) -> list[AdaptiveThrottleReview]:
    out: list[AdaptiveThrottleReview] = []
    for item in items:
        derived = new_adaptive_throttle_review(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def estimate_adaptive_throttle_review(item: AdaptiveThrottleReview) -> str:
    return normalize_rolling_throttle_request_code(item.code)
