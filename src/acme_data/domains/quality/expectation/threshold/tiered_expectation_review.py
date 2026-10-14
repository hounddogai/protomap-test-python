"""Tiered expectation reviews: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class TieredExpectationReviewStatus(StrEnum):
    """Where a tiered expectation review is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TieredExpectationReview:
    """One tiered expectation review, with what the planners need to act on it."""

    code: str
    label: str
    column: str
    retries: int
    bytes_scanned: int
    threshold: float
    drift: float
    freshness_hours: int
    created_at: int
    category: str
    checksum: str
    status: TieredExpectationReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredExpectationReviewStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TieredExpectationReviewStatus) -> bool:
        match self.status:
            case TieredExpectationReviewStatus.DRAFT:
                return next_ == TieredExpectationReviewStatus.ACTIVE
            case TieredExpectationReviewStatus.PENDING:
                match next_:
                    case TieredExpectationReviewStatus.SUSPENDED:
                        return True
                return False
            case TieredExpectationReviewStatus.ACTIVE:
                match next_:
                    case TieredExpectationReviewStatus.SUSPENDED | TieredExpectationReviewStatus.CLOSED:
                        return True
                return False
            case TieredExpectationReviewStatus.SUSPENDED:
                return next_ == TieredExpectationReviewStatus.CLOSED
        return False

    def move_to(self, next_: TieredExpectationReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered expectation review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_exposure(self) -> float:
        return round(float(self.retries) * float(self.bytes_scanned), 2)

    def copy(self) -> TieredExpectationReview:
        return TieredExpectationReview(
            code=self.code,
            label=self.label,
            column=self.column,
            retries=self.retries,
            bytes_scanned=self.bytes_scanned,
            threshold=self.threshold,
            drift=self.drift,
            freshness_hours=self.freshness_hours,
            created_at=self.created_at,
            category=self.category,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_tiered_expectation_review(code: str, label: str) -> TieredExpectationReview:
    """Starts a tiered expectation review in status draft."""
    return TieredExpectationReview(
        code=code,
        label=label,
        column="",
        retries=0,
        bytes_scanned=0,
        threshold=0.0,
        drift=0.0,
        freshness_hours=0,
        created_at=0,
        category="",
        checksum="",
        status=TieredExpectationReviewStatus.DRAFT,
    )


class TieredExpectationReviewRule(Protocol):
    """A rule a tiered expectation review must pass. Check returns its problems, or none."""

    def check(self, item: TieredExpectationReview) -> list[str]: ...


@dataclass
class TieredExpectationReviewAllowedColumnRule:
    allowed: list[str]

    def check(self, item: TieredExpectationReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is too long"]
        return []


@dataclass
class TieredExpectationReviewRetriesRangeRule:
    min: int
    max: int

    def check(self, item: TieredExpectationReview) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class TieredExpectationReviewThresholdRangeRule:
    min: float
    max: float

    def check(self, item: TieredExpectationReview) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class TieredExpectationReviewRequiredCategoryRule:
    message: str

    def check(self, item: TieredExpectationReview) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredExpectationReviewRequiredLabelRule:
    message: str

    def check(self, item: TieredExpectationReview) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredExpectationReviewValidator:
    """Runs every rule of a tiered expectation review."""

    rules: list[TieredExpectationReviewRule]

    def validate(self, item: TieredExpectationReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredExpectationReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredExpectationReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_expectation_review_validator() -> TieredExpectationReviewValidator:
    return TieredExpectationReviewValidator(
        rules=[TieredExpectationReviewAllowedColumnRule(allowed=["pending", "tiered"]), TieredExpectationReviewRetriesRangeRule(min=255, max=86400), TieredExpectationReviewThresholdRangeRule(min=2.8, max=1604.7), TieredExpectationReviewRequiredCategoryRule(message="tiered expectation review needs an entry"), TieredExpectationReviewRequiredLabelRule(message="tiered expectation review needs this field")],
    )


class TieredExpectationReviewStore(Protocol):
    """Keeps tiered expectation reviews by code."""

    def find(self, code: str) -> TieredExpectationReview | None: ...

    def save(self, item: TieredExpectationReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredExpectationReview]: ...


@dataclass
class MemoryTieredExpectationReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredExpectationReview]
    order: list[str]

    def find(self, code: str) -> TieredExpectationReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredExpectationReview) -> None:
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

    def list(self) -> list[TieredExpectationReview]:
        out: list[TieredExpectationReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_expectation_review_store() -> TieredExpectationReviewStore:
    return MemoryTieredExpectationReviewStore(items={}, order=[])


@dataclass
class CachedTieredExpectationReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredExpectationReviewStore
    entries: dict[str, TieredExpectationReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredExpectationReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredExpectationReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredExpectationReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredExpectationReview]:
        return self.inner.list()


def new_cached_tiered_expectation_review_store(
    inner: MemoryTieredExpectationReviewStore,
    ttl: int,
    clock: Clock,
) -> TieredExpectationReviewStore:
    return CachedTieredExpectationReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredExpectationReviewQuery:
    """Selects tiered expectation reviews. Empty fields match all."""

    category: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredExpectationReview) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredExpectationReview]) -> list[TieredExpectationReview]:
        matched: list[TieredExpectationReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_expectation_reviews(
    store: TieredExpectationReviewStore,
    query: TieredExpectationReviewQuery,
) -> list[TieredExpectationReview]:
    return query.apply(store.list())


@dataclass
class TieredExpectationReviewManager:
    """Moves tiered expectation reviews through their life cycle and keeps a journal of what it did."""

    store: TieredExpectationReviewStore
    validator: TieredExpectationReviewValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered expectation review {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredExpectationReviewStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered expectation review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredExpectationReviewStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_tiered_expectation_review_manager(
    store: TieredExpectationReviewStore,
    clock: Clock,
) -> TieredExpectationReviewManager:
    return TieredExpectationReviewManager(
        store=store,
        validator=default_tiered_expectation_review_validator(),
        clock=clock,
        journal=[],
    )


def classify_tiered_expectation_review(score: float) -> str:
    """Names the band a tiered expectation review score falls in."""
    if score < 10.6:
        return "watch"
    if score < 21.1:
        return "ok"
    if score < 33.3:
        return "high"
    return "critical"


def normalize_tiered_expectation_review_code(code: str) -> str:
    """Puts a tiered expectation review code in its canonical TER- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TER-"):
        return clean
    return f"TER-{clean.replace(' ', '-')}"


def tiered_expectation_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 42268.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 42268.0:
            break
        spent += amount
        accepted += 1
    return accepted
