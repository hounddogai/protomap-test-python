"""Weighted dead letter reviews: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class WeightedDeadLetterReviewStatus(StrEnum):
    """Where a weighted dead letter review is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WeightedDeadLetterReview:
    """A weighted dead letter review. Its code is unique within a tenant."""

    code: str
    title: str
    window_days: int
    reviewer: str
    job_id: str
    weight: float
    status: WeightedDeadLetterReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedDeadLetterReviewStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WeightedDeadLetterReviewStatus) -> bool:
        match self.status:
            case WeightedDeadLetterReviewStatus.IDLE:
                return next_ == WeightedDeadLetterReviewStatus.DRAINING or next_ == WeightedDeadLetterReviewStatus.STOPPED
            case WeightedDeadLetterReviewStatus.WARMING:
                return next_ == WeightedDeadLetterReviewStatus.READY or next_ == WeightedDeadLetterReviewStatus.DRAINING
            case WeightedDeadLetterReviewStatus.READY:
                return next_ == WeightedDeadLetterReviewStatus.DRAINING or next_ == WeightedDeadLetterReviewStatus.STOPPED
            case WeightedDeadLetterReviewStatus.DRAINING:
                match next_:
                    case WeightedDeadLetterReviewStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedDeadLetterReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted dead letter review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_value(self) -> float:
        return round(self.weight - float(self.window_days), 2)

    def copy(self) -> WeightedDeadLetterReview:
        return WeightedDeadLetterReview(
            code=self.code,
            title=self.title,
            window_days=self.window_days,
            reviewer=self.reviewer,
            job_id=self.job_id,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_dead_letter_review(code: str, title: str) -> WeightedDeadLetterReview:
    """Starts a weighted dead letter review in status idle."""
    return WeightedDeadLetterReview(
        code=code,
        title=title,
        window_days=0,
        reviewer="",
        job_id="",
        weight=0.0,
        status=WeightedDeadLetterReviewStatus.IDLE,
    )


class WeightedDeadLetterReviewRule(Protocol):
    """A rule a weighted dead letter review must pass. Check returns its problems, or none."""

    def check(self, item: WeightedDeadLetterReview) -> list[str]: ...


@dataclass
class WeightedDeadLetterReviewWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: WeightedDeadLetterReview) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedDeadLetterReviewAllowedReviewerRule:
    allowed: list[str]

    def check(self, item: WeightedDeadLetterReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.reviewer) in self.allowed:
            return [f"reviewer {item.reviewer} is not allowed"]
        return []


@dataclass
class WeightedDeadLetterReviewRequiredCodeRule:
    message: str

    def check(self, item: WeightedDeadLetterReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedDeadLetterReviewValidator:
    """Runs every rule of a weighted dead letter review."""

    rules: list[WeightedDeadLetterReviewRule]

    def validate(self, item: WeightedDeadLetterReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedDeadLetterReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedDeadLetterReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_dead_letter_review_validator() -> WeightedDeadLetterReviewValidator:
    return WeightedDeadLetterReviewValidator(
        rules=[WeightedDeadLetterReviewWindowDaysRangeRule(min=16, max=1000), WeightedDeadLetterReviewAllowedReviewerRule(allowed=["manual", "tiered", "tiered"]), WeightedDeadLetterReviewRequiredCodeRule(message="weighted dead letter review needs a value")],
    )


class WeightedDeadLetterReviewStore(Protocol):
    """Keeps weighted dead letter reviews by code."""

    def find(self, code: str) -> WeightedDeadLetterReview | None: ...

    def save(self, item: WeightedDeadLetterReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedDeadLetterReview]: ...


@dataclass
class MemoryWeightedDeadLetterReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedDeadLetterReview]
    order: list[str]

    def find(self, code: str) -> WeightedDeadLetterReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedDeadLetterReview) -> None:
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

    def list(self) -> list[WeightedDeadLetterReview]:
        out: list[WeightedDeadLetterReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_dead_letter_review_store() -> WeightedDeadLetterReviewStore:
    return MemoryWeightedDeadLetterReviewStore(items={}, order=[])


@dataclass
class CachedWeightedDeadLetterReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedDeadLetterReviewStore
    entries: dict[str, WeightedDeadLetterReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedDeadLetterReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedDeadLetterReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedDeadLetterReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedDeadLetterReview]:
        return self.inner.list()


def new_cached_weighted_dead_letter_review_store(
    inner: MemoryWeightedDeadLetterReviewStore,
    ttl: int,
    clock: Clock,
) -> WeightedDeadLetterReviewStore:
    return CachedWeightedDeadLetterReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedDeadLetterReviewQuery:
    """Selects weighted dead letter reviews. Empty fields match all."""

    title: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedDeadLetterReview) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedDeadLetterReview]) -> list[WeightedDeadLetterReview]:
        matched: list[WeightedDeadLetterReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_dead_letter_reviews(
    store: WeightedDeadLetterReviewStore,
    query: WeightedDeadLetterReviewQuery,
) -> list[WeightedDeadLetterReview]:
    return query.apply(store.list())


class WeightedDeadLetterReviewFactor(Protocol):
    """One step of the weighted dead letter review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedDeadLetterReview, value: float) -> float: ...


@dataclass
class PercentWeightedDeadLetterReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedDeadLetterReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapWeightedDeadLetterReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedDeadLetterReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedWeightedDeadLetterReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedDeadLetterReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleWeightedDeadLetterReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: WeightedDeadLetterReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingWeightedDeadLetterReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedDeadLetterReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class WeightedDeadLetterReviewEngine:
    """Runs the weighted dead letter review steps in order and keeps a trace of each."""

    steps: list[WeightedDeadLetterReviewFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedDeadLetterReview) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedDeadLetterReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_dead_letter_review_engine(flags: Registry) -> WeightedDeadLetterReviewEngine:
    return WeightedDeadLetterReviewEngine(
        steps=[PercentWeightedDeadLetterReviewAdjuster(percent=6.3), CapWeightedDeadLetterReviewAdjuster(cap=20231.0), FlaggedWeightedDeadLetterReviewAdjuster(flags=flags, flag="weighted-dead-letter-review-scheduled", percent=-4.7), TitleWeightedDeadLetterReviewAdjuster(factors={"west": 1.37, "east": 1.17, "central": 1.26}), RoundingWeightedDeadLetterReviewAdjuster(step=1.0)],
        trace=[],
        floor=3.5,
        ceiling=5818.3,
    )


@dataclass
class WeightedDeadLetterReviewView:
    """How screens and exports show a weighted dead letter review."""

    code: str
    title_text: str
    window_days: str
    reviewer_text: str
    job_id: str
    weight: str
    status_label: str


def to_weighted_dead_letter_review_view(item: WeightedDeadLetterReview) -> WeightedDeadLetterReviewView:
    return WeightedDeadLetterReviewView(
        code=item.code,
        title_text=item.title,
        window_days=str(item.window_days),
        reviewer_text=truncate(item.reviewer, 120),
        job_id=item.job_id,
        weight=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_dead_letter_review_views(
    items: list[WeightedDeadLetterReview],
) -> list[WeightedDeadLetterReviewView]:
    views: list[WeightedDeadLetterReviewView] = []
    for item in items:
        views.append(to_weighted_dead_letter_review_view(item))
    return views


def sum_weighted_dead_letter_review_view(view: WeightedDeadLetterReviewView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_weight = float(view.weight)
    return float(parsed_window_days) + parsed_weight


@dataclass
class WeightedDeadLetterReviewService:
    """Moves weighted dead letter reviews through their life cycle and keeps a journal of what it did."""

    store: WeightedDeadLetterReviewStore
    validator: WeightedDeadLetterReviewValidator
    clock: Clock
    journal: list[str]
    engine: WeightedDeadLetterReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted dead letter review {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedDeadLetterReviewStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted dead letter review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedDeadLetterReviewStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted dead letter review {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_weighted_dead_letter_review_service(
    store: WeightedDeadLetterReviewStore,
    clock: Clock,
    flags: Registry,
) -> WeightedDeadLetterReviewService:
    return WeightedDeadLetterReviewService(
        store=store,
        validator=default_weighted_dead_letter_review_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_dead_letter_review_engine(flags),
    )


def weighted_dead_letter_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 94062.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 94062.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_weighted_dead_letter_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_weighted_dead_letter_review_code(code: str) -> str:
    """Puts a weighted dead letter review code in its canonical WDLR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WDLR-"):
        return clean
    return f"WDLR-{clean.replace(' ', '-')}"


def weighted_dead_letter_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600
