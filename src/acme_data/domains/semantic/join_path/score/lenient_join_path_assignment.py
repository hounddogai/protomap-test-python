"""Lenient join path assignments: the record, its validation rules, stores, calculation, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.dimension_slot.dimension_draft import DimensionDraft
from acme_data.domains.semantic.dimension.dimension_slot.seasonal_dimension_record import (
    seasonal_dimension_record_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LenientJoinPathAssignmentStatus(StrEnum):
    """Where a lenient join path assignment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LenientJoinPathAssignment:
    """A lenient join path assignment. Its code is unique within a tenant."""

    code: str
    title: str
    attributes: dict[str, str]
    rate: float
    duration_minutes: int
    attempts: int
    channel: str
    dataset_id: str
    drift: float
    starts_at: int
    minimum: float
    status: LenientJoinPathAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientJoinPathAssignmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LenientJoinPathAssignmentStatus) -> bool:
        match self.status:
            case LenientJoinPathAssignmentStatus.OPEN:
                match next_:
                    case LenientJoinPathAssignmentStatus.REOPENED | LenientJoinPathAssignmentStatus.ARCHIVED:
                        return True
                return False
            case LenientJoinPathAssignmentStatus.IN_REVIEW:
                match next_:
                    case LenientJoinPathAssignmentStatus.REOPENED:
                        return True
                return False
            case LenientJoinPathAssignmentStatus.RESOLVED:
                match next_:
                    case LenientJoinPathAssignmentStatus.ARCHIVED:
                        return True
                return False
            case LenientJoinPathAssignmentStatus.REOPENED:
                return next_ == LenientJoinPathAssignmentStatus.ARCHIVED
        return False

    def move_to(self, next_: LenientJoinPathAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient join path assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_total(self) -> float:
        return round(self.rate - float(self.starts_at), 2)

    def copy(self) -> LenientJoinPathAssignment:
        return LenientJoinPathAssignment(
            code=self.code,
            title=self.title,
            attributes=self.attributes,
            rate=self.rate,
            duration_minutes=self.duration_minutes,
            attempts=self.attempts,
            channel=self.channel,
            dataset_id=self.dataset_id,
            drift=self.drift,
            starts_at=self.starts_at,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_lenient_join_path_assignment(code: str, title: str) -> LenientJoinPathAssignment:
    """Starts a lenient join path assignment in status open."""
    return LenientJoinPathAssignment(
        code=code,
        title=title,
        attributes={},
        rate=0.0,
        duration_minutes=0,
        attempts=0,
        channel="",
        dataset_id="",
        drift=0.0,
        starts_at=0,
        minimum=0.0,
        status=LenientJoinPathAssignmentStatus.OPEN,
    )


class LenientJoinPathAssignmentRule(Protocol):
    """A rule a lenient join path assignment must pass. Check returns its problems, or none."""

    def check(self, item: LenientJoinPathAssignment) -> list[str]: ...


@dataclass
class LenientJoinPathAssignmentCodePrefixRule:
    prefix: str

    def check(self, item: LenientJoinPathAssignment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientJoinPathAssignmentRequiredChannelRule:
    message: str

    def check(self, item: LenientJoinPathAssignment) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientJoinPathAssignmentAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: LenientJoinPathAssignment) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class LenientJoinPathAssignmentValidator:
    """Runs every rule of a lenient join path assignment."""

    rules: list[LenientJoinPathAssignmentRule]

    def validate(self, item: LenientJoinPathAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientJoinPathAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientJoinPathAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_join_path_assignment_validator() -> LenientJoinPathAssignmentValidator:
    return LenientJoinPathAssignmentValidator(
        rules=[LenientJoinPathAssignmentCodePrefixRule(prefix="OPS"), LenientJoinPathAssignmentRequiredChannelRule(message="lenient join path assignment needs this field"), LenientJoinPathAssignmentAttemptsRangeRule(min=16, max=1000)],
    )


class LenientJoinPathAssignmentStore(Protocol):
    """Keeps lenient join path assignments by code."""

    def find(self, code: str) -> LenientJoinPathAssignment | None: ...

    def save(self, item: LenientJoinPathAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientJoinPathAssignment]: ...


@dataclass
class MemoryLenientJoinPathAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientJoinPathAssignment]
    order: list[str]

    def find(self, code: str) -> LenientJoinPathAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientJoinPathAssignment) -> None:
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

    def list(self) -> list[LenientJoinPathAssignment]:
        out: list[LenientJoinPathAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_join_path_assignment_store() -> LenientJoinPathAssignmentStore:
    return MemoryLenientJoinPathAssignmentStore(items={}, order=[])


@dataclass
class CachedLenientJoinPathAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientJoinPathAssignmentStore
    entries: dict[str, LenientJoinPathAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientJoinPathAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientJoinPathAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientJoinPathAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientJoinPathAssignment]:
        return self.inner.list()


def new_cached_lenient_join_path_assignment_store(
    inner: MemoryLenientJoinPathAssignmentStore,
    ttl: int,
    clock: Clock,
) -> LenientJoinPathAssignmentStore:
    return CachedLenientJoinPathAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientJoinPathAssignmentQuery:
    """Selects lenient join path assignments. Empty fields match all."""

    channel: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientJoinPathAssignment) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientJoinPathAssignment]) -> list[LenientJoinPathAssignment]:
        matched: list[LenientJoinPathAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_join_path_assignments(
    store: LenientJoinPathAssignmentStore,
    query: LenientJoinPathAssignmentQuery,
) -> list[LenientJoinPathAssignment]:
    return query.apply(store.list())


class LenientJoinPathAssignmentAdjuster(Protocol):
    """One step of the lenient join path assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientJoinPathAssignment, value: float) -> float: ...


@dataclass
class CapLenientJoinPathAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientJoinPathAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumLenientJoinPathAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientJoinPathAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedLenientJoinPathAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientJoinPathAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientJoinPathAssignmentRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: LenientJoinPathAssignment, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class TieredLenientJoinPathAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientJoinPathAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ChannelLenientJoinPathAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: LenientJoinPathAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LenientJoinPathAssignmentEngine:
    """Runs the lenient join path assignment steps in order and keeps a trace of each."""

    steps: list[LenientJoinPathAssignmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LenientJoinPathAssignment) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[LenientJoinPathAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_lenient_join_path_assignment_engine(flags: Registry) -> LenientJoinPathAssignmentEngine:
    return LenientJoinPathAssignmentEngine(
        steps=[CapLenientJoinPathAssignmentAdjuster(cap=2371.0), MinimumLenientJoinPathAssignmentAdjuster(minimum=24.7), FlaggedLenientJoinPathAssignmentAdjuster(flags=flags, flag="lenient-join-path-assignment-global", percent=-2.5), LenientJoinPathAssignmentRateOffsetAdjuster(weight=1.83), TieredLenientJoinPathAssignmentAdjuster(bounds=[1652.0, 5926.0, 6198.0], rates=[1.04, 1.17, 1.01]), ChannelLenientJoinPathAssignmentAdjuster(factors={"north": 1.04})],
        trace=[],
        floor=4.7,
        ceiling=35702.8,
    )


def lenient_join_path_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 70470.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 70470.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_lenient_join_path_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-join-path-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_dimension_drafts_for_assignment(items: list[DimensionDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_lenient_join_path_assignments_from_draft(items: list[DimensionDraft]) -> list[LenientJoinPathAssignment]:
    out: list[LenientJoinPathAssignment] = []
    for item in items:
        derived = new_lenient_join_path_assignment(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def settle_lenient_join_path_assignment(item: LenientJoinPathAssignment) -> str:
    return seasonal_dimension_record_bucket(item.projected_total())
