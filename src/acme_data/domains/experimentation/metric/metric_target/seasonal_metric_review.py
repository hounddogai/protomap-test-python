"""Seasonal metric reviews: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class SeasonalMetricReviewStatus(StrEnum):
    """Where a seasonal metric review is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SeasonalMetricReview:
    """The record of a seasonal metric review and its current status."""

    code: str
    name: str
    visible: bool
    quantity: int
    expires_at: int
    row_count: int
    channel: str
    owner_id: str
    segment: str
    created_at: int
    checksum: str
    status: SeasonalMetricReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalMetricReviewStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SeasonalMetricReviewStatus) -> bool:
        match self.status:
            case SeasonalMetricReviewStatus.OPEN:
                match next_:
                    case SeasonalMetricReviewStatus.IN_REVIEW | SeasonalMetricReviewStatus.REOPENED:
                        return True
                return False
            case SeasonalMetricReviewStatus.IN_REVIEW:
                match next_:
                    case SeasonalMetricReviewStatus.REOPENED:
                        return True
                return False
            case SeasonalMetricReviewStatus.RESOLVED:
                return next_ == SeasonalMetricReviewStatus.REOPENED or next_ == SeasonalMetricReviewStatus.ARCHIVED
            case SeasonalMetricReviewStatus.REOPENED:
                match next_:
                    case SeasonalMetricReviewStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalMetricReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal metric review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'seasonal metric review'} {self.code}"

    def weighted_total(self) -> float:
        return round(float(self.created_at) * float(self.row_count), 2)

    def copy(self) -> SeasonalMetricReview:
        return SeasonalMetricReview(
            code=self.code,
            name=self.name,
            visible=self.visible,
            quantity=self.quantity,
            expires_at=self.expires_at,
            row_count=self.row_count,
            channel=self.channel,
            owner_id=self.owner_id,
            segment=self.segment,
            created_at=self.created_at,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_seasonal_metric_review(code: str, name: str) -> SeasonalMetricReview:
    """Starts a seasonal metric review in status open."""
    return SeasonalMetricReview(
        code=code,
        name=name,
        visible=False,
        quantity=0,
        expires_at=0,
        row_count=0,
        channel="",
        owner_id="",
        segment="",
        created_at=0,
        checksum="",
        status=SeasonalMetricReviewStatus.OPEN,
    )


class SeasonalMetricReviewRule(Protocol):
    """A rule a seasonal metric review must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalMetricReview) -> list[str]: ...


@dataclass
class SeasonalMetricReviewCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalMetricReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalMetricReviewExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalMetricReview) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalMetricReviewRequiredChannelRule:
    message: str

    def check(self, item: SeasonalMetricReview) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalMetricReviewNameLengthRule:
    max_length: int

    def check(self, item: SeasonalMetricReview) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalMetricReviewRequiredNameRule:
    message: str

    def check(self, item: SeasonalMetricReview) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalMetricReviewAllowedCodeRule:
    allowed: list[str]

    def check(self, item: SeasonalMetricReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class SeasonalMetricReviewValidator:
    """Runs every rule of a seasonal metric review."""

    rules: list[SeasonalMetricReviewRule]

    def validate(self, item: SeasonalMetricReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalMetricReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalMetricReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_metric_review_validator() -> SeasonalMetricReviewValidator:
    return SeasonalMetricReviewValidator(
        rules=[SeasonalMetricReviewCodePrefixRule(prefix="ACM"), SeasonalMetricReviewExpiresAtRangeRule(min=16, max=16), SeasonalMetricReviewRequiredChannelRule(message="seasonal metric review needs an entry"), SeasonalMetricReviewNameLengthRule(max_length=64), SeasonalMetricReviewRequiredNameRule(message="seasonal metric review needs a value"), SeasonalMetricReviewAllowedCodeRule(allowed=["fallback", "tiered"])],
    )


class SeasonalMetricReviewStore(Protocol):
    """Keeps seasonal metric reviews by code."""

    def find(self, code: str) -> SeasonalMetricReview | None: ...

    def save(self, item: SeasonalMetricReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalMetricReview]: ...


@dataclass
class MemorySeasonalMetricReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalMetricReview]
    order: list[str]

    def find(self, code: str) -> SeasonalMetricReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalMetricReview) -> None:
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

    def list(self) -> list[SeasonalMetricReview]:
        out: list[SeasonalMetricReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_metric_review_store() -> SeasonalMetricReviewStore:
    return MemorySeasonalMetricReviewStore(items={}, order=[])


@dataclass
class CachedSeasonalMetricReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalMetricReviewStore
    entries: dict[str, SeasonalMetricReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalMetricReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalMetricReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalMetricReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalMetricReview]:
        return self.inner.list()


def new_cached_seasonal_metric_review_store(
    inner: MemorySeasonalMetricReviewStore,
    ttl: int,
    clock: Clock,
) -> SeasonalMetricReviewStore:
    return CachedSeasonalMetricReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalMetricReviewQuery:
    """Selects seasonal metric reviews. Empty fields match all."""

    channel: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalMetricReview) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalMetricReview]) -> list[SeasonalMetricReview]:
        matched: list[SeasonalMetricReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_metric_reviews(
    store: SeasonalMetricReviewStore,
    query: SeasonalMetricReviewQuery,
) -> list[SeasonalMetricReview]:
    return query.apply(store.list())


class SeasonalMetricReviewFactor(Protocol):
    """One step of the seasonal metric review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalMetricReview, value: float) -> float: ...


@dataclass
class RoundingSeasonalMetricReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalMetricReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentSeasonalMetricReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalMetricReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumSeasonalMetricReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalMetricReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SeasonalMetricReviewEngine:
    """Runs the seasonal metric review steps in order and keeps a trace of each."""

    steps: list[SeasonalMetricReviewFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalMetricReview) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[SeasonalMetricReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_metric_review_engine() -> SeasonalMetricReviewEngine:
    return SeasonalMetricReviewEngine(
        steps=[RoundingSeasonalMetricReviewAdjuster(step=5.0), PercentSeasonalMetricReviewAdjuster(percent=8.2), MinimumSeasonalMetricReviewAdjuster(minimum=24.5)],
        trace=[],
        floor=4.5,
        ceiling=70031.4,
    )


@dataclass
class SeasonalMetricReviewView:
    """How screens and exports show a seasonal metric review."""

    code: str
    name: str
    visible_text: str
    quantity: str
    expires_at: str
    row_count: str
    channel: str
    owner_id_text: str
    segment: str
    created_at: str
    checksum: str
    status_label: str


def to_seasonal_metric_review_view(item: SeasonalMetricReview) -> SeasonalMetricReviewView:
    return SeasonalMetricReviewView(
        code=truncate(item.code, 64),
        name=item.name,
        visible_text=f"{item.visible}",
        quantity=str(item.quantity),
        expires_at=str(item.expires_at),
        row_count=str(item.row_count),
        channel=item.channel,
        owner_id_text=item.owner_id,
        segment=truncate(item.segment, 120),
        created_at=str(item.created_at),
        checksum=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_metric_review_views(items: list[SeasonalMetricReview]) -> list[SeasonalMetricReviewView]:
    views: list[SeasonalMetricReviewView] = []
    for item in items:
        views.append(to_seasonal_metric_review_view(item))
    return views


def sum_seasonal_metric_review_view(view: SeasonalMetricReviewView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_expires_at = int(view.expires_at)
    parsed_row_count = int(view.row_count)
    return float(parsed_quantity) + float(parsed_expires_at) + float(parsed_row_count)


@dataclass
class SeasonalMetricReviewService:
    """Moves seasonal metric reviews through their life cycle and keeps a journal of what it did."""

    store: SeasonalMetricReviewStore
    validator: SeasonalMetricReviewValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalMetricReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal metric review {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalMetricReviewStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal metric review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalMetricReviewStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal metric review {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_seasonal_metric_review_service(
    store: SeasonalMetricReviewStore,
    clock: Clock,
) -> SeasonalMetricReviewService:
    return SeasonalMetricReviewService(
        store=store,
        validator=default_seasonal_metric_review_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_metric_review_engine(),
    )


def seasonal_metric_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 7639.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 7639.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_seasonal_metric_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-metric-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
