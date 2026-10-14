"""Scheduled parameter reviews: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class ScheduledParameterReviewStatus(StrEnum):
    """Where a scheduled parameter review is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduledParameterReview:
    """One scheduled parameter review, with what the planners need to act on it."""

    code: str
    label: str
    pinned: bool
    reviewer: str
    schema_version: int
    watermark: int
    sequence: int
    retries: int
    batch_size: int
    status: ScheduledParameterReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledParameterReviewStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduledParameterReviewStatus) -> bool:
        match self.status:
            case ScheduledParameterReviewStatus.PLANNED:
                match next_:
                    case ScheduledParameterReviewStatus.CANCELLED:
                        return True
                return False
            case ScheduledParameterReviewStatus.SCHEDULED:
                return next_ == ScheduledParameterReviewStatus.COMPLETED or next_ == ScheduledParameterReviewStatus.CANCELLED
            case ScheduledParameterReviewStatus.IN_PROGRESS:
                match next_:
                    case ScheduledParameterReviewStatus.CANCELLED:
                        return True
                return False
            case ScheduledParameterReviewStatus.COMPLETED:
                match next_:
                    case ScheduledParameterReviewStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledParameterReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled parameter review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_volume(self) -> float:
        return round(float(self.retries) * float(self.watermark), 2)

    def copy(self) -> ScheduledParameterReview:
        return ScheduledParameterReview(
            code=self.code,
            label=self.label,
            pinned=self.pinned,
            reviewer=self.reviewer,
            schema_version=self.schema_version,
            watermark=self.watermark,
            sequence=self.sequence,
            retries=self.retries,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_parameter_review(code: str, label: str) -> ScheduledParameterReview:
    """Starts a scheduled parameter review in status planned."""
    return ScheduledParameterReview(
        code=code,
        label=label,
        pinned=False,
        reviewer="",
        schema_version=0,
        watermark=0,
        sequence=0,
        retries=0,
        batch_size=0,
        status=ScheduledParameterReviewStatus.PLANNED,
    )


class ScheduledParameterReviewRule(Protocol):
    """A rule a scheduled parameter review must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledParameterReview) -> list[str]: ...


@dataclass
class ScheduledParameterReviewSequenceRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledParameterReview) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class ScheduledParameterReviewReviewerLengthRule:
    max_length: int

    def check(self, item: ScheduledParameterReview) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledParameterReviewWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledParameterReview) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class ScheduledParameterReviewValidator:
    """Runs every rule of a scheduled parameter review."""

    rules: list[ScheduledParameterReviewRule]

    def validate(self, item: ScheduledParameterReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledParameterReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledParameterReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_parameter_review_validator() -> ScheduledParameterReviewValidator:
    return ScheduledParameterReviewValidator(
        rules=[ScheduledParameterReviewSequenceRangeRule(min=32, max=3600), ScheduledParameterReviewReviewerLengthRule(max_length=1000), ScheduledParameterReviewWatermarkRangeRule(min=120, max=255)],
    )


class ScheduledParameterReviewStore(Protocol):
    """Keeps scheduled parameter reviews by code."""

    def find(self, code: str) -> ScheduledParameterReview | None: ...

    def save(self, item: ScheduledParameterReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledParameterReview]: ...


@dataclass
class MemoryScheduledParameterReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledParameterReview]
    order: list[str]

    def find(self, code: str) -> ScheduledParameterReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledParameterReview) -> None:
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

    def list(self) -> list[ScheduledParameterReview]:
        out: list[ScheduledParameterReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_parameter_review_store() -> ScheduledParameterReviewStore:
    return MemoryScheduledParameterReviewStore(items={}, order=[])


@dataclass
class CachedScheduledParameterReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledParameterReviewStore
    entries: dict[str, ScheduledParameterReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledParameterReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledParameterReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledParameterReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledParameterReview]:
        return self.inner.list()


def new_cached_scheduled_parameter_review_store(
    inner: MemoryScheduledParameterReviewStore,
    ttl: int,
    clock: Clock,
) -> ScheduledParameterReviewStore:
    return CachedScheduledParameterReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledParameterReviewQuery:
    """Selects scheduled parameter reviews. Empty fields match all."""

    label: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledParameterReview) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledParameterReview]) -> list[ScheduledParameterReview]:
        matched: list[ScheduledParameterReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_parameter_reviews(
    store: ScheduledParameterReviewStore,
    query: ScheduledParameterReviewQuery,
) -> list[ScheduledParameterReview]:
    return query.apply(store.list())


@dataclass
class ScheduledParameterReviewWorkflow:
    """Moves scheduled parameter reviews through their life cycle and keeps a journal of what it did."""

    store: ScheduledParameterReviewStore
    validator: ScheduledParameterReviewValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled parameter review {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledParameterReviewStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled parameter review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledParameterReviewStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_scheduled_parameter_review_workflow(
    store: ScheduledParameterReviewStore,
    clock: Clock,
) -> ScheduledParameterReviewWorkflow:
    return ScheduledParameterReviewWorkflow(
        store=store,
        validator=default_scheduled_parameter_review_validator(),
        clock=clock,
        journal=[],
    )


def scheduled_parameter_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.23
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_scheduled_parameter_review_code(code: str) -> str:
    """Puts a scheduled parameter review code in its canonical SPR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SPR-"):
        return clean
    return f"SPR-{clean.replace(' ', '-')}"


def scheduled_parameter_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 33112.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 33112.0:
            break
        spent += amount
        accepted += 1
    return accepted
