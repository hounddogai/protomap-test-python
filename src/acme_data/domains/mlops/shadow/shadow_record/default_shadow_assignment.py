"""Default shadow assignments: the record, its stores, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.run_review.batched_training_run_batch import BatchedTrainingRunBatch
from acme_data.domains.mlops.training_run.run_review.lenient_training_run_threshold import (
    lenient_training_run_threshold_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class DefaultShadowAssignmentStatus(StrEnum):
    """Where a default shadow assignment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DefaultShadowAssignment:
    """One default shadow assignment, with what the planners need to act on it."""

    code: str
    title: str
    ends_at: int
    partition: str
    cost: float
    drift: float
    channel: str
    status: DefaultShadowAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultShadowAssignmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DefaultShadowAssignmentStatus) -> bool:
        match self.status:
            case DefaultShadowAssignmentStatus.NEW:
                match next_:
                    case DefaultShadowAssignmentStatus.FAILED:
                        return True
                return False
            case DefaultShadowAssignmentStatus.QUEUED:
                return next_ == DefaultShadowAssignmentStatus.FAILED
            case DefaultShadowAssignmentStatus.RUNNING:
                return next_ == DefaultShadowAssignmentStatus.DONE
            case DefaultShadowAssignmentStatus.DONE:
                match next_:
                    case DefaultShadowAssignmentStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultShadowAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default shadow assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_volume(self) -> float:
        return round(float(self.ends_at) - self.cost, 2)

    def copy(self) -> DefaultShadowAssignment:
        return DefaultShadowAssignment(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            partition=self.partition,
            cost=self.cost,
            drift=self.drift,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_default_shadow_assignment(code: str, title: str) -> DefaultShadowAssignment:
    """Starts a default shadow assignment in status new."""
    return DefaultShadowAssignment(
        code=code,
        title=title,
        ends_at=0,
        partition="",
        cost=0.0,
        drift=0.0,
        channel="",
        status=DefaultShadowAssignmentStatus.NEW,
    )


class DefaultShadowAssignmentStore(Protocol):
    """Keeps default shadow assignments by code."""

    def find(self, code: str) -> DefaultShadowAssignment | None: ...

    def save(self, item: DefaultShadowAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultShadowAssignment]: ...


@dataclass
class MemoryDefaultShadowAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultShadowAssignment]
    order: list[str]

    def find(self, code: str) -> DefaultShadowAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultShadowAssignment) -> None:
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

    def list(self) -> list[DefaultShadowAssignment]:
        out: list[DefaultShadowAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_shadow_assignment_store() -> DefaultShadowAssignmentStore:
    return MemoryDefaultShadowAssignmentStore(items={}, order=[])


@dataclass
class CachedDefaultShadowAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultShadowAssignmentStore
    entries: dict[str, DefaultShadowAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultShadowAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultShadowAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultShadowAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultShadowAssignment]:
        return self.inner.list()


def new_cached_default_shadow_assignment_store(
    inner: MemoryDefaultShadowAssignmentStore,
    ttl: int,
    clock: Clock,
) -> DefaultShadowAssignmentStore:
    return CachedDefaultShadowAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultShadowAssignmentQuery:
    """Selects default shadow assignments. Empty fields match all."""

    channel: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultShadowAssignment) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultShadowAssignment]) -> list[DefaultShadowAssignment]:
        matched: list[DefaultShadowAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_shadow_assignments(
    store: DefaultShadowAssignmentStore,
    query: DefaultShadowAssignmentQuery,
) -> list[DefaultShadowAssignment]:
    return query.apply(store.list())


class DefaultShadowAssignmentAdjuster(Protocol):
    """One step of the default shadow assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultShadowAssignment, value: float) -> float: ...


@dataclass
class ChannelDefaultShadowAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: DefaultShadowAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredDefaultShadowAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultShadowAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedDefaultShadowAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultShadowAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultShadowAssignmentCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: DefaultShadowAssignment, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class PercentDefaultShadowAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultShadowAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDefaultShadowAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultShadowAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DefaultShadowAssignmentEngine:
    """Runs the default shadow assignment steps in order and keeps a trace of each."""

    steps: list[DefaultShadowAssignmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultShadowAssignment) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[DefaultShadowAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_shadow_assignment_engine(flags: Registry) -> DefaultShadowAssignmentEngine:
    return DefaultShadowAssignmentEngine(
        steps=[ChannelDefaultShadowAssignmentAdjuster(factors={"central": 0.73, "north": 0.71}), TieredDefaultShadowAssignmentAdjuster(bounds=[811.0, 3036.0, 9732.0], rates=[1.04, 0.9, 0.86]), FlaggedDefaultShadowAssignmentAdjuster(flags=flags, flag="default-shadow-assignment-pending", percent=-5.7), DefaultShadowAssignmentCostOffsetAdjuster(weight=1.92), PercentDefaultShadowAssignmentAdjuster(percent=2.8), RoundingDefaultShadowAssignmentAdjuster(step=0.05)],
        trace=[],
        floor=1.3,
        ceiling=11577.9,
    )


@dataclass
class DefaultShadowAssignmentView:
    """How screens and exports show a default shadow assignment."""

    code: str
    title: str
    ends_at_text: str
    partition: str
    cost: str
    drift: str
    channel: str
    status_label: str


def to_default_shadow_assignment_view(item: DefaultShadowAssignment) -> DefaultShadowAssignmentView:
    return DefaultShadowAssignmentView(
        code=item.code,
        title=item.title,
        ends_at_text=str(item.ends_at),
        partition=item.partition,
        cost=format(item.cost, ".2f"),
        drift=format(item.drift, ".2f"),
        channel=truncate(item.channel, 64),
        status_label=f"{item.status}".upper(),
    )


def to_default_shadow_assignment_views(items: list[DefaultShadowAssignment]) -> list[DefaultShadowAssignmentView]:
    views: list[DefaultShadowAssignmentView] = []
    for item in items:
        views.append(to_default_shadow_assignment_view(item))
    return views


def sum_default_shadow_assignment_view(view: DefaultShadowAssignmentView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    parsed_cost = float(view.cost)
    parsed_drift = float(view.drift)
    return float(parsed_ends_at) + parsed_cost + parsed_drift


def default_shadow_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def normalize_default_shadow_assignment_code(code: str) -> str:
    """Puts a default shadow assignment code in its canonical DSA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DSA-"):
        return clean
    return f"DSA-{clean.replace(' ', '-')}"


def classify_default_shadow_assignment(score: float) -> str:
    """Names the band a default shadow assignment score falls in."""
    if score < 2.3:
        return "elevated"
    if score < 12.4:
        return "minimal"
    if score < 31.4:
        return "critical"
    if score < 50.0:
        return "low"
    return "medium"


def probe_default_shadow_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-shadow-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_batched_training_run_batches_for_assignment(items: list[BatchedTrainingRunBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_default_shadow_assignments_from_batch(
    items: list[BatchedTrainingRunBatch],
) -> list[DefaultShadowAssignment]:
    out: list[DefaultShadowAssignment] = []
    for item in items:
        derived = new_default_shadow_assignment(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def apply_default_shadow_assignment(item: DefaultShadowAssignment) -> float:
    return lenient_training_run_threshold_weight(2, True)
