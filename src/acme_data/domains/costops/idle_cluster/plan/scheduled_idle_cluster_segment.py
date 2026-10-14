"""Scheduled idle cluster segments: the record, its validation rules, stores, calculation, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.cost_estimate.seasonal_query_cost_estimate import (
    SeasonalQueryCostEstimate,
    seasonal_query_cost_estimate_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduledIdleClusterSegmentStatus(StrEnum):
    """Where a scheduled idle cluster segment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledIdleClusterSegment:
    """The record of a scheduled idle cluster segment and its current status."""

    code: str
    title: str
    ceiling: float
    null_ratio: float
    attempts: int
    threshold: float
    status: ScheduledIdleClusterSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledIdleClusterSegmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledIdleClusterSegmentStatus) -> bool:
        match self.status:
            case ScheduledIdleClusterSegmentStatus.PROPOSED:
                match next_:
                    case ScheduledIdleClusterSegmentStatus.APPROVED | ScheduledIdleClusterSegmentStatus.REJECTED:
                        return True
                return False
            case ScheduledIdleClusterSegmentStatus.APPROVED:
                return next_ == ScheduledIdleClusterSegmentStatus.REJECTED
            case ScheduledIdleClusterSegmentStatus.REJECTED:
                match next_:
                    case ScheduledIdleClusterSegmentStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledIdleClusterSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled idle cluster segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'scheduled idle cluster segment'} {self.code}"

    def weighted_volume(self) -> float:
        return round(self.null_ratio * float(self.attempts), 2)

    def copy(self) -> ScheduledIdleClusterSegment:
        return ScheduledIdleClusterSegment(
            code=self.code,
            title=self.title,
            ceiling=self.ceiling,
            null_ratio=self.null_ratio,
            attempts=self.attempts,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_idle_cluster_segment(code: str, title: str) -> ScheduledIdleClusterSegment:
    """Starts a scheduled idle cluster segment in status proposed."""
    return ScheduledIdleClusterSegment(
        code=code,
        title=title,
        ceiling=0.0,
        null_ratio=0.0,
        attempts=0,
        threshold=0.0,
        status=ScheduledIdleClusterSegmentStatus.PROPOSED,
    )


class ScheduledIdleClusterSegmentRule(Protocol):
    """A rule a scheduled idle cluster segment must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledIdleClusterSegment) -> list[str]: ...


@dataclass
class ScheduledIdleClusterSegmentAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ScheduledIdleClusterSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is too long"]
        return []


@dataclass
class ScheduledIdleClusterSegmentCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledIdleClusterSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledIdleClusterSegmentRequiredTitleRule:
    message: str

    def check(self, item: ScheduledIdleClusterSegment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledIdleClusterSegmentValidator:
    """Runs every rule of a scheduled idle cluster segment."""

    rules: list[ScheduledIdleClusterSegmentRule]

    def validate(self, item: ScheduledIdleClusterSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledIdleClusterSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledIdleClusterSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_idle_cluster_segment_validator() -> ScheduledIdleClusterSegmentValidator:
    return ScheduledIdleClusterSegmentValidator(
        rules=[ScheduledIdleClusterSegmentAllowedTitleRule(allowed=["pending", "capped", "seasonal"]), ScheduledIdleClusterSegmentCodeLengthRule(max_length=16), ScheduledIdleClusterSegmentRequiredTitleRule(message="scheduled idle cluster segment needs an entry")],
    )


class ScheduledIdleClusterSegmentStore(Protocol):
    """Keeps scheduled idle cluster segments by code."""

    def find(self, code: str) -> ScheduledIdleClusterSegment | None: ...

    def save(self, item: ScheduledIdleClusterSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledIdleClusterSegment]: ...


@dataclass
class MemoryScheduledIdleClusterSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledIdleClusterSegment]
    order: list[str]

    def find(self, code: str) -> ScheduledIdleClusterSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledIdleClusterSegment) -> None:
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

    def list(self) -> list[ScheduledIdleClusterSegment]:
        out: list[ScheduledIdleClusterSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_idle_cluster_segment_store() -> ScheduledIdleClusterSegmentStore:
    return MemoryScheduledIdleClusterSegmentStore(items={}, order=[])


@dataclass
class CachedScheduledIdleClusterSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledIdleClusterSegmentStore
    entries: dict[str, ScheduledIdleClusterSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledIdleClusterSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledIdleClusterSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledIdleClusterSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledIdleClusterSegment]:
        return self.inner.list()


def new_cached_scheduled_idle_cluster_segment_store(
    inner: MemoryScheduledIdleClusterSegmentStore,
    ttl: int,
    clock: Clock,
) -> ScheduledIdleClusterSegmentStore:
    return CachedScheduledIdleClusterSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledIdleClusterSegmentQuery:
    """Selects scheduled idle cluster segments. Empty fields match all."""

    title: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledIdleClusterSegment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledIdleClusterSegment]) -> list[ScheduledIdleClusterSegment]:
        matched: list[ScheduledIdleClusterSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_idle_cluster_segments(
    store: ScheduledIdleClusterSegmentStore,
    query: ScheduledIdleClusterSegmentQuery,
) -> list[ScheduledIdleClusterSegment]:
    return query.apply(store.list())


class ScheduledIdleClusterSegmentFactor(Protocol):
    """One step of the scheduled idle cluster segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledIdleClusterSegment, value: float) -> float: ...


@dataclass
class TitleScheduledIdleClusterSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ScheduledIdleClusterSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumScheduledIdleClusterSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledIdleClusterSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedScheduledIdleClusterSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledIdleClusterSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledIdleClusterSegmentEngine:
    """Runs the scheduled idle cluster segment steps in order and keeps a trace of each."""

    steps: list[ScheduledIdleClusterSegmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledIdleClusterSegment) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[ScheduledIdleClusterSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_idle_cluster_segment_engine(flags: Registry) -> ScheduledIdleClusterSegmentEngine:
    return ScheduledIdleClusterSegmentEngine(
        steps=[TitleScheduledIdleClusterSegmentAdjuster(factors={"south": 1.05}), MinimumScheduledIdleClusterSegmentAdjuster(minimum=31.9), FlaggedScheduledIdleClusterSegmentAdjuster(flags=flags, flag="scheduled-idle-cluster-segment-fallback", percent=2.9)],
        trace=[],
        floor=3.9,
        ceiling=22532.5,
    )


@dataclass
class ScheduledIdleClusterSegmentDesk:
    """Moves scheduled idle cluster segments through their life cycle and keeps a journal of what it did."""

    store: ScheduledIdleClusterSegmentStore
    validator: ScheduledIdleClusterSegmentValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledIdleClusterSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled idle cluster segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledIdleClusterSegmentStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled idle cluster segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledIdleClusterSegmentStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled idle cluster segment {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_scheduled_idle_cluster_segment_desk(
    store: ScheduledIdleClusterSegmentStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledIdleClusterSegmentDesk:
    return ScheduledIdleClusterSegmentDesk(
        store=store,
        validator=default_scheduled_idle_cluster_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_idle_cluster_segment_engine(flags),
    )


def probe_scheduled_idle_cluster_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-idle-cluster-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_scheduled_idle_cluster_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_idle_cluster_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def scheduled_idle_cluster_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 76669.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 76669.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_seasonal_query_cost_estimates_for_segment(items: list[SeasonalQueryCostEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_scheduled_idle_cluster_segments_from_estimate(
    items: list[SeasonalQueryCostEstimate],
) -> list[ScheduledIdleClusterSegment]:
    out: list[ScheduledIdleClusterSegment] = []
    for item in items:
        derived = new_scheduled_idle_cluster_segment(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def resolve_scheduled_idle_cluster_segment(item: ScheduledIdleClusterSegment) -> str:
    return seasonal_query_cost_estimate_bucket(item.weighted_volume())
