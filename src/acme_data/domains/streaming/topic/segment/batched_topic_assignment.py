"""Batched topic assignments: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize


class BatchedTopicAssignmentStatus(StrEnum):
    """Where a batched topic assignment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class BatchedTopicAssignment:
    """One batched topic assignment, with what the planners need to act on it."""

    code: str
    title: str
    reviewer: str
    owner_team: str
    quantity: int
    discount: float
    maximum: float
    null_ratio: float
    score: float
    status: BatchedTopicAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedTopicAssignmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: BatchedTopicAssignmentStatus) -> bool:
        match self.status:
            case BatchedTopicAssignmentStatus.OPEN:
                return next_ == BatchedTopicAssignmentStatus.REOPENED
            case BatchedTopicAssignmentStatus.IN_REVIEW:
                match next_:
                    case BatchedTopicAssignmentStatus.RESOLVED | BatchedTopicAssignmentStatus.REOPENED:
                        return True
                return False
            case BatchedTopicAssignmentStatus.RESOLVED:
                match next_:
                    case BatchedTopicAssignmentStatus.ARCHIVED:
                        return True
                return False
            case BatchedTopicAssignmentStatus.REOPENED:
                return next_ == BatchedTopicAssignmentStatus.ARCHIVED
        return False

    def move_to(self, next_: BatchedTopicAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched topic assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'batched topic assignment'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(self.discount + float(self.quantity), 2)

    def copy(self) -> BatchedTopicAssignment:
        return BatchedTopicAssignment(
            code=self.code,
            title=self.title,
            reviewer=self.reviewer,
            owner_team=self.owner_team,
            quantity=self.quantity,
            discount=self.discount,
            maximum=self.maximum,
            null_ratio=self.null_ratio,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_batched_topic_assignment(code: str, title: str) -> BatchedTopicAssignment:
    """Starts a batched topic assignment in status open."""
    return BatchedTopicAssignment(
        code=code,
        title=title,
        reviewer="",
        owner_team="",
        quantity=0,
        discount=0.0,
        maximum=0.0,
        null_ratio=0.0,
        score=0.0,
        status=BatchedTopicAssignmentStatus.OPEN,
    )


class BatchedTopicAssignmentRule(Protocol):
    """A rule a batched topic assignment must pass. Check returns its problems, or none."""

    def check(self, item: BatchedTopicAssignment) -> list[str]: ...


@dataclass
class BatchedTopicAssignmentOwnerTeamLengthRule:
    max_length: int

    def check(self, item: BatchedTopicAssignment) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedTopicAssignmentCodePrefixRule:
    prefix: str

    def check(self, item: BatchedTopicAssignment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedTopicAssignmentRequiredTitleRule:
    message: str

    def check(self, item: BatchedTopicAssignment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedTopicAssignmentMaximumRangeRule:
    min: float
    max: float

    def check(self, item: BatchedTopicAssignment) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class BatchedTopicAssignmentRequiredCodeRule:
    message: str

    def check(self, item: BatchedTopicAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedTopicAssignmentValidator:
    """Runs every rule of a batched topic assignment."""

    rules: list[BatchedTopicAssignmentRule]

    def validate(self, item: BatchedTopicAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedTopicAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedTopicAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_topic_assignment_validator() -> BatchedTopicAssignmentValidator:
    return BatchedTopicAssignmentValidator(
        rules=[BatchedTopicAssignmentOwnerTeamLengthRule(max_length=16), BatchedTopicAssignmentCodePrefixRule(prefix="X"), BatchedTopicAssignmentRequiredTitleRule(message="batched topic assignment needs an entry"), BatchedTopicAssignmentMaximumRangeRule(min=0.7, max=1403.1), BatchedTopicAssignmentRequiredCodeRule(message="batched topic assignment needs this field")],
    )


class BatchedTopicAssignmentStore(Protocol):
    """Keeps batched topic assignments by code."""

    def find(self, code: str) -> BatchedTopicAssignment | None: ...

    def save(self, item: BatchedTopicAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedTopicAssignment]: ...


@dataclass
class MemoryBatchedTopicAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedTopicAssignment]
    order: list[str]

    def find(self, code: str) -> BatchedTopicAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedTopicAssignment) -> None:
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

    def list(self) -> list[BatchedTopicAssignment]:
        out: list[BatchedTopicAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_topic_assignment_store() -> BatchedTopicAssignmentStore:
    return MemoryBatchedTopicAssignmentStore(items={}, order=[])


@dataclass
class CachedBatchedTopicAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedTopicAssignmentStore
    entries: dict[str, BatchedTopicAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedTopicAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedTopicAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedTopicAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedTopicAssignment]:
        return self.inner.list()


def new_cached_batched_topic_assignment_store(
    inner: MemoryBatchedTopicAssignmentStore,
    ttl: int,
    clock: Clock,
) -> BatchedTopicAssignmentStore:
    return CachedBatchedTopicAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedTopicAssignmentQuery:
    """Selects batched topic assignments. Empty fields match all."""

    owner_team: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedTopicAssignment) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedTopicAssignment]) -> list[BatchedTopicAssignment]:
        matched: list[BatchedTopicAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_topic_assignments(
    store: BatchedTopicAssignmentStore,
    query: BatchedTopicAssignmentQuery,
) -> list[BatchedTopicAssignment]:
    return query.apply(store.list())


class BatchedTopicAssignmentModifier(Protocol):
    """One step of the batched topic assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedTopicAssignment, value: float) -> float: ...


@dataclass
class FlaggedBatchedTopicAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedTopicAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class OwnerTeamBatchedTopicAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: BatchedTopicAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentBatchedTopicAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedTopicAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredBatchedTopicAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedTopicAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapBatchedTopicAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedTopicAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class BatchedTopicAssignmentEngine:
    """Runs the batched topic assignment steps in order and keeps a trace of each."""

    steps: list[BatchedTopicAssignmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedTopicAssignment) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[BatchedTopicAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_topic_assignment_engine(flags: Registry) -> BatchedTopicAssignmentEngine:
    return BatchedTopicAssignmentEngine(
        steps=[FlaggedBatchedTopicAssignmentAdjuster(flags=flags, flag="batched-topic-assignment-weighted", percent=2.1), OwnerTeamBatchedTopicAssignmentAdjuster(factors={"west": 0.98}), PercentBatchedTopicAssignmentAdjuster(percent=15.4), TieredBatchedTopicAssignmentAdjuster(bounds=[2071.0, 5188.0], rates=[0.92, 1.13]), CapBatchedTopicAssignmentAdjuster(cap=42611.0)],
        trace=[],
        floor=2.6,
        ceiling=92251.0,
    )


def batched_topic_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def normalize_batched_topic_assignment_code(code: str) -> str:
    """Puts a batched topic assignment code in its canonical BTA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BTA-"):
        return clean
    return f"BTA-{clean.replace(' ', '-')}"
