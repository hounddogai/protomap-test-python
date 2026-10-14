"""Lenient dead letter assignments: the record, its validation rules, stores, calculation, reports, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.summary.lenient_partition_plan_snapshot import (
    LenientPartitionPlanSnapshot,
)
from acme_data.domains.streaming.partition_plan.summary.tiered_partition_plan_forecast import (
    tiered_partition_plan_forecast_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientDeadLetterAssignmentStatus(StrEnum):
    """Where a lenient dead letter assignment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LenientDeadLetterAssignment:
    """A lenient dead letter assignment. Its code is unique within a tenant."""

    code: str
    name: str
    grace_days: int
    source: str
    score: float
    amount: float
    region: str
    partition: str
    status: LenientDeadLetterAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientDeadLetterAssignmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LenientDeadLetterAssignmentStatus) -> bool:
        match self.status:
            case LenientDeadLetterAssignmentStatus.REQUESTED:
                match next_:
                    case LenientDeadLetterAssignmentStatus.GRANTED | LenientDeadLetterAssignmentStatus.REVOKED:
                        return True
                return False
            case LenientDeadLetterAssignmentStatus.GRANTED:
                match next_:
                    case LenientDeadLetterAssignmentStatus.REVOKED:
                        return True
                return False
            case LenientDeadLetterAssignmentStatus.REVOKED:
                match next_:
                    case LenientDeadLetterAssignmentStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientDeadLetterAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient dead letter assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_load(self) -> float:
        return round(float(self.grace_days) * self.amount, 2)

    def copy(self) -> LenientDeadLetterAssignment:
        return LenientDeadLetterAssignment(
            code=self.code,
            name=self.name,
            grace_days=self.grace_days,
            source=self.source,
            score=self.score,
            amount=self.amount,
            region=self.region,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_lenient_dead_letter_assignment(code: str, name: str) -> LenientDeadLetterAssignment:
    """Starts a lenient dead letter assignment in status requested."""
    return LenientDeadLetterAssignment(
        code=code,
        name=name,
        grace_days=0,
        source="",
        score=0.0,
        amount=0.0,
        region="",
        partition="",
        status=LenientDeadLetterAssignmentStatus.REQUESTED,
    )


class LenientDeadLetterAssignmentRule(Protocol):
    """A rule a lenient dead letter assignment must pass. Check returns its problems, or none."""

    def check(self, item: LenientDeadLetterAssignment) -> list[str]: ...


@dataclass
class LenientDeadLetterAssignmentRequiredCodeRule:
    message: str

    def check(self, item: LenientDeadLetterAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientDeadLetterAssignmentAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LenientDeadLetterAssignment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class LenientDeadLetterAssignmentSourceLengthRule:
    max_length: int

    def check(self, item: LenientDeadLetterAssignment) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientDeadLetterAssignmentRequiredRegionRule:
    message: str

    def check(self, item: LenientDeadLetterAssignment) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientDeadLetterAssignmentGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: LenientDeadLetterAssignment) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class LenientDeadLetterAssignmentAmountRangeRule:
    min: float
    max: float

    def check(self, item: LenientDeadLetterAssignment) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientDeadLetterAssignmentValidator:
    """Runs every rule of a lenient dead letter assignment."""

    rules: list[LenientDeadLetterAssignmentRule]

    def validate(self, item: LenientDeadLetterAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientDeadLetterAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientDeadLetterAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_dead_letter_assignment_validator() -> LenientDeadLetterAssignmentValidator:
    return LenientDeadLetterAssignmentValidator(
        rules=[LenientDeadLetterAssignmentRequiredCodeRule(message="lenient dead letter assignment needs this field"), LenientDeadLetterAssignmentAllowedCodeRule(allowed=[]), LenientDeadLetterAssignmentSourceLengthRule(max_length=32), LenientDeadLetterAssignmentRequiredRegionRule(message="lenient dead letter assignment needs a value"), LenientDeadLetterAssignmentGraceDaysRangeRule(min=16, max=64), LenientDeadLetterAssignmentAmountRangeRule(min=9.8, max=2385.5)],
    )


class LenientDeadLetterAssignmentStore(Protocol):
    """Keeps lenient dead letter assignments by code."""

    def find(self, code: str) -> LenientDeadLetterAssignment | None: ...

    def save(self, item: LenientDeadLetterAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientDeadLetterAssignment]: ...


@dataclass
class MemoryLenientDeadLetterAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientDeadLetterAssignment]
    order: list[str]

    def find(self, code: str) -> LenientDeadLetterAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientDeadLetterAssignment) -> None:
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

    def list(self) -> list[LenientDeadLetterAssignment]:
        out: list[LenientDeadLetterAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_dead_letter_assignment_store() -> LenientDeadLetterAssignmentStore:
    return MemoryLenientDeadLetterAssignmentStore(items={}, order=[])


@dataclass
class CachedLenientDeadLetterAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientDeadLetterAssignmentStore
    entries: dict[str, LenientDeadLetterAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientDeadLetterAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientDeadLetterAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientDeadLetterAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientDeadLetterAssignment]:
        return self.inner.list()


def new_cached_lenient_dead_letter_assignment_store(
    inner: MemoryLenientDeadLetterAssignmentStore,
    ttl: int,
    clock: Clock,
) -> LenientDeadLetterAssignmentStore:
    return CachedLenientDeadLetterAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientDeadLetterAssignmentQuery:
    """Selects lenient dead letter assignments. Empty fields match all."""

    source: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientDeadLetterAssignment) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientDeadLetterAssignment]) -> list[LenientDeadLetterAssignment]:
        matched: list[LenientDeadLetterAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_dead_letter_assignments(
    store: LenientDeadLetterAssignmentStore,
    query: LenientDeadLetterAssignmentQuery,
) -> list[LenientDeadLetterAssignment]:
    return query.apply(store.list())


class LenientDeadLetterAssignmentAdjuster(Protocol):
    """One step of the lenient dead letter assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientDeadLetterAssignment, value: float) -> float: ...


@dataclass
class FlaggedLenientDeadLetterAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientDeadLetterAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLenientDeadLetterAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientDeadLetterAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LenientDeadLetterAssignmentAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: LenientDeadLetterAssignment, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class LenientDeadLetterAssignmentEngine:
    """Runs the lenient dead letter assignment steps in order and keeps a trace of each."""

    steps: list[LenientDeadLetterAssignmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientDeadLetterAssignment) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[LenientDeadLetterAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_dead_letter_assignment_engine(flags: Registry) -> LenientDeadLetterAssignmentEngine:
    return LenientDeadLetterAssignmentEngine(
        steps=[FlaggedLenientDeadLetterAssignmentAdjuster(flags=flags, flag="lenient-dead-letter-assignment-scheduled", percent=4.6), CapLenientDeadLetterAssignmentAdjuster(cap=16597.0), LenientDeadLetterAssignmentAmountOffsetAdjuster(weight=1.31)],
        trace=[],
        floor=4.7,
        ceiling=14803.8,
    )


@dataclass
class LenientDeadLetterAssignmentReport:
    """Totals of lenient dead letter assignments by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_lenient_dead_letter_assignment_report(
    title: str,
    items: list[LenientDeadLetterAssignment],
    clock: Clock,
) -> LenientDeadLetterAssignmentReport:
    groups: dict[str, list[LenientDeadLetterAssignment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientDeadLetterAssignment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return LenientDeadLetterAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_lenient_dead_letter_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_lenient_dead_letter_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-dead-letter-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_lenient_partition_plan_snapshots_for_assignment(
    items: list[LenientPartitionPlanSnapshot],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_lenient_dead_letter_assignments_from_snapshot(
    items: list[LenientPartitionPlanSnapshot],
) -> list[LenientDeadLetterAssignment]:
    out: list[LenientDeadLetterAssignment] = []
    for item in items:
        derived = new_lenient_dead_letter_assignment(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def merge_lenient_dead_letter_assignment(item: LenientDeadLetterAssignment) -> str:
    return tiered_partition_plan_forecast_bucket(item.net_load())
