"""Quarantine reviews: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.set_baseline.capped_rule_set_baseline import (
    classify_capped_rule_set_baseline,
)
from acme_data.domains.quality.rule_set.set_baseline.primary_rule_set_allocation import PrimaryRuleSetAllocation
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class QuarantineReviewStatus(StrEnum):
    """Where a quarantine review is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class QuarantineReview:
    """The record of a quarantine review and its current status."""

    code: str
    name: str
    notes: str
    budget: float
    duration_minutes: int
    category: str
    contact_email: str
    pinned: bool
    reviewer: str
    accuracy: float
    status: QuarantineReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineReviewStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: QuarantineReviewStatus) -> bool:
        match self.status:
            case QuarantineReviewStatus.DRAFT:
                return next_ == QuarantineReviewStatus.PENDING or next_ == QuarantineReviewStatus.CLOSED
            case QuarantineReviewStatus.PENDING:
                match next_:
                    case QuarantineReviewStatus.CLOSED:
                        return True
                return False
            case QuarantineReviewStatus.ACTIVE:
                return next_ == QuarantineReviewStatus.CLOSED
            case QuarantineReviewStatus.SUSPENDED:
                match next_:
                    case QuarantineReviewStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: QuarantineReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_exposure(self) -> float:
        return round(float(self.duration_minutes) + self.budget, 2)

    def copy(self) -> QuarantineReview:
        return QuarantineReview(
            code=self.code,
            name=self.name,
            notes=self.notes,
            budget=self.budget,
            duration_minutes=self.duration_minutes,
            category=self.category,
            contact_email=self.contact_email,
            pinned=self.pinned,
            reviewer=self.reviewer,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_quarantine_review(code: str, name: str) -> QuarantineReview:
    """Starts a quarantine review in status draft."""
    return QuarantineReview(
        code=code,
        name=name,
        notes="",
        budget=0.0,
        duration_minutes=0,
        category="",
        contact_email="",
        pinned=False,
        reviewer="",
        accuracy=0.0,
        status=QuarantineReviewStatus.DRAFT,
    )


class QuarantineReviewRule(Protocol):
    """A rule a quarantine review must pass. Check returns its problems, or none."""

    def check(self, item: QuarantineReview) -> list[str]: ...


@dataclass
class QuarantineReviewCodeLengthRule:
    max_length: int

    def check(self, item: QuarantineReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineReviewRequiredNameRule:
    message: str

    def check(self, item: QuarantineReview) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineReviewDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: QuarantineReview) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QuarantineReviewRequiredCategoryRule:
    message: str

    def check(self, item: QuarantineReview) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineReviewCategoryLengthRule:
    max_length: int

    def check(self, item: QuarantineReview) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineReviewNotesLengthRule:
    max_length: int

    def check(self, item: QuarantineReview) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineReviewValidator:
    """Runs every rule of a quarantine review."""

    rules: list[QuarantineReviewRule]

    def validate(self, item: QuarantineReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QuarantineReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantineReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_review_validator() -> QuarantineReviewValidator:
    return QuarantineReviewValidator(
        rules=[QuarantineReviewCodeLengthRule(max_length=120), QuarantineReviewRequiredNameRule(message="quarantine review needs this field"), QuarantineReviewDurationMinutesRangeRule(min=64, max=120), QuarantineReviewRequiredCategoryRule(message="quarantine review needs this field"), QuarantineReviewCategoryLengthRule(max_length=86400), QuarantineReviewNotesLengthRule(max_length=3600)],
    )


class QuarantineReviewStore(Protocol):
    """Keeps quarantine reviews by code."""

    def find(self, code: str) -> QuarantineReview | None: ...

    def save(self, item: QuarantineReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QuarantineReview]: ...


@dataclass
class MemoryQuarantineReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QuarantineReview]
    order: list[str]

    def find(self, code: str) -> QuarantineReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QuarantineReview) -> None:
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

    def list(self) -> list[QuarantineReview]:
        out: list[QuarantineReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_quarantine_review_store() -> QuarantineReviewStore:
    return MemoryQuarantineReviewStore(items={}, order=[])


@dataclass
class CachedQuarantineReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQuarantineReviewStore
    entries: dict[str, QuarantineReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QuarantineReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QuarantineReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QuarantineReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QuarantineReview]:
        return self.inner.list()


def new_cached_quarantine_review_store(
    inner: MemoryQuarantineReviewStore,
    ttl: int,
    clock: Clock,
) -> QuarantineReviewStore:
    return CachedQuarantineReviewStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QuarantineReviewQuery:
    """Selects quarantine reviews. Empty fields match all."""

    category: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: QuarantineReview) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QuarantineReview]) -> list[QuarantineReview]:
        matched: list[QuarantineReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_quarantine_reviews(store: QuarantineReviewStore, query: QuarantineReviewQuery) -> list[QuarantineReview]:
    return query.apply(store.list())


class QuarantineReviewStep(Protocol):
    """One step of the quarantine review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QuarantineReview, value: float) -> float: ...


@dataclass
class QuarantineReviewAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: QuarantineReview, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class PercentQuarantineReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QuarantineReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapQuarantineReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QuarantineReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class QuarantineReviewEngine:
    """Runs the quarantine review steps in order and keeps a trace of each."""

    steps: list[QuarantineReviewStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: QuarantineReview) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[QuarantineReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_quarantine_review_engine() -> QuarantineReviewEngine:
    return QuarantineReviewEngine(
        steps=[QuarantineReviewAccuracyOffsetAdjuster(weight=1.82), PercentQuarantineReviewAdjuster(percent=-15.1), CapQuarantineReviewAdjuster(cap=31660.0)],
        trace=[],
        floor=2.1,
        ceiling=87190.2,
    )


@dataclass
class QuarantineReviewService:
    """Moves quarantine reviews through their life cycle and keeps a journal of what it did."""

    store: QuarantineReviewStore
    validator: QuarantineReviewValidator
    clock: Clock
    journal: list[str]
    engine: QuarantineReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine review {code} not found")
        self.validator.require_valid(item)
        item.move_to(QuarantineReviewStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QuarantineReviewStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine review {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_quarantine_review_service(store: QuarantineReviewStore, clock: Clock) -> QuarantineReviewService:
    return QuarantineReviewService(
        store=store,
        validator=default_quarantine_review_validator(),
        clock=clock,
        journal=[],
        engine=default_quarantine_review_engine(),
    )


def quarantine_review_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def quarantine_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 12973.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 12973.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_primary_rule_set_allocations_for_review(items: list[PrimaryRuleSetAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_quarantine_reviews_from_allocation(items: list[PrimaryRuleSetAllocation]) -> list[QuarantineReview]:
    out: list[QuarantineReview] = []
    for item in items:
        derived = new_quarantine_review(item.code + "-next", item.label())
        out.append(derived)
    return out


def settle_quarantine_review(item: QuarantineReview) -> str:
    return classify_capped_rule_set_baseline(item.net_exposure())
