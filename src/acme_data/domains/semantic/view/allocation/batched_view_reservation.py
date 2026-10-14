"""Batched view reservations: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BatchedViewReservationStatus(StrEnum):
    """Where a batched view reservation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BatchedViewReservation:
    """A batched view reservation as the view team keeps it."""

    code: str
    name: str
    freshness_hours: int
    budget: float
    pinned: bool
    threshold: float
    reviewer: str
    sample_rate: float
    discount: float
    cost: float
    maximum: float
    status: BatchedViewReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedViewReservationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BatchedViewReservationStatus) -> bool:
        match self.status:
            case BatchedViewReservationStatus.DRAFT:
                return next_ == BatchedViewReservationStatus.SUSPENDED or next_ == BatchedViewReservationStatus.CLOSED
            case BatchedViewReservationStatus.PENDING:
                match next_:
                    case BatchedViewReservationStatus.ACTIVE | BatchedViewReservationStatus.SUSPENDED:
                        return True
                return False
            case BatchedViewReservationStatus.ACTIVE:
                return next_ == BatchedViewReservationStatus.SUSPENDED
            case BatchedViewReservationStatus.SUSPENDED:
                return next_ == BatchedViewReservationStatus.CLOSED
        return False

    def move_to(self, next_: BatchedViewReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched view reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_value(self) -> float:
        return round(self.threshold - self.sample_rate, 2)

    def copy(self) -> BatchedViewReservation:
        return BatchedViewReservation(
            code=self.code,
            name=self.name,
            freshness_hours=self.freshness_hours,
            budget=self.budget,
            pinned=self.pinned,
            threshold=self.threshold,
            reviewer=self.reviewer,
            sample_rate=self.sample_rate,
            discount=self.discount,
            cost=self.cost,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_view_reservation(code: str, name: str) -> BatchedViewReservation:
    """Starts a batched view reservation in status draft."""
    return BatchedViewReservation(
        code=code,
        name=name,
        freshness_hours=0,
        budget=0.0,
        pinned=False,
        threshold=0.0,
        reviewer="",
        sample_rate=0.0,
        discount=0.0,
        cost=0.0,
        maximum=0.0,
        status=BatchedViewReservationStatus.DRAFT,
    )


class BatchedViewReservationRule(Protocol):
    """A rule a batched view reservation must pass. Check returns its problems, or none."""

    def check(self, item: BatchedViewReservation) -> list[str]: ...


@dataclass
class BatchedViewReservationRequiredReviewerRule:
    message: str

    def check(self, item: BatchedViewReservation) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedViewReservationFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: BatchedViewReservation) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class BatchedViewReservationPinnedGuardRule:
    limit: int

    def check(self, item: BatchedViewReservation) -> list[str]:
        if item.pinned and item.freshness_hours > self.limit:
            return [f"freshness hours {item.freshness_hours} exceeds {self.limit} while pinned"]
        return []


@dataclass
class BatchedViewReservationSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: BatchedViewReservation) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedViewReservationReviewerLengthRule:
    max_length: int

    def check(self, item: BatchedViewReservation) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedViewReservationRequiredNameRule:
    message: str

    def check(self, item: BatchedViewReservation) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedViewReservationValidator:
    """Runs every rule of a batched view reservation."""

    rules: list[BatchedViewReservationRule]

    def validate(self, item: BatchedViewReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedViewReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedViewReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_view_reservation_validator() -> BatchedViewReservationValidator:
    return BatchedViewReservationValidator(
        rules=[BatchedViewReservationRequiredReviewerRule(message="batched view reservation needs this field"), BatchedViewReservationFreshnessHoursRangeRule(min=16, max=255), BatchedViewReservationPinnedGuardRule(limit=16), BatchedViewReservationSampleRateRangeRule(min=1.8, max=4440.0), BatchedViewReservationReviewerLengthRule(max_length=255), BatchedViewReservationRequiredNameRule(message="batched view reservation needs a value")],
    )


class BatchedViewReservationStore(Protocol):
    """Keeps batched view reservations by code."""

    def find(self, code: str) -> BatchedViewReservation | None: ...

    def save(self, item: BatchedViewReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedViewReservation]: ...


@dataclass
class MemoryBatchedViewReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedViewReservation]
    order: list[str]

    def find(self, code: str) -> BatchedViewReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedViewReservation) -> None:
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

    def list(self) -> list[BatchedViewReservation]:
        out: list[BatchedViewReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_view_reservation_store() -> BatchedViewReservationStore:
    return MemoryBatchedViewReservationStore(items={}, order=[])


@dataclass
class CachedBatchedViewReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedViewReservationStore
    entries: dict[str, BatchedViewReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedViewReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedViewReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedViewReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedViewReservation]:
        return self.inner.list()


def new_cached_batched_view_reservation_store(
    inner: MemoryBatchedViewReservationStore,
    ttl: int,
    clock: Clock,
) -> BatchedViewReservationStore:
    return CachedBatchedViewReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedViewReservationQuery:
    """Selects batched view reservations. Empty fields match all."""

    name: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedViewReservation) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedViewReservation]) -> list[BatchedViewReservation]:
        matched: list[BatchedViewReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_view_reservations(
    store: BatchedViewReservationStore,
    query: BatchedViewReservationQuery,
) -> list[BatchedViewReservation]:
    return query.apply(store.list())


@dataclass
class BatchedViewReservationService:
    """Moves batched view reservations through their life cycle and keeps a journal of what it did."""

    store: BatchedViewReservationStore
    validator: BatchedViewReservationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched view reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedViewReservationStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched view reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedViewReservationStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_batched_view_reservation_service(
    store: BatchedViewReservationStore,
    clock: Clock,
) -> BatchedViewReservationService:
    return BatchedViewReservationService(
        store=store,
        validator=default_batched_view_reservation_validator(),
        clock=clock,
        journal=[],
    )


def probe_batched_view_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-view-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_batched_view_reservation(score: float) -> str:
    """Names the band a batched view reservation score falls in."""
    if score < 5.1:
        return "elevated"
    if score < 32.8:
        return "watch"
    if score < 83.2:
        return "low"
    return "medium"


def merge_batched_view_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
