"""Fallback experiment schedules: the record, its stores, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.tiered_experiment_draft.batched_experiment_baseline import (
    classify_batched_experiment_baseline,
)
from acme_data.domains.experimentation.experiment.tiered_experiment_draft.weighted_experiment_draft import (
    WeightedExperimentDraft,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class FallbackExperimentScheduleStatus(StrEnum):
    """Where a fallback experiment schedule is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FallbackExperimentSchedule:
    """A fallback experiment schedule as the experiment team keeps it."""

    code: str
    title: str
    model_id: str
    quantity: int
    priority: int
    contact_email: str
    timezone: str
    discount: float
    minimum: float
    description: str
    status: FallbackExperimentScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackExperimentScheduleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FallbackExperimentScheduleStatus) -> bool:
        match self.status:
            case FallbackExperimentScheduleStatus.DRAFT:
                return next_ == FallbackExperimentScheduleStatus.ACTIVE
            case FallbackExperimentScheduleStatus.PENDING:
                match next_:
                    case FallbackExperimentScheduleStatus.SUSPENDED | FallbackExperimentScheduleStatus.CLOSED:
                        return True
                return False
            case FallbackExperimentScheduleStatus.ACTIVE:
                return next_ == FallbackExperimentScheduleStatus.SUSPENDED
            case FallbackExperimentScheduleStatus.SUSPENDED:
                match next_:
                    case FallbackExperimentScheduleStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackExperimentScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback experiment schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_exposure(self) -> float:
        return round(float(self.priority) * self.discount, 2)

    def copy(self) -> FallbackExperimentSchedule:
        return FallbackExperimentSchedule(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            quantity=self.quantity,
            priority=self.priority,
            contact_email=self.contact_email,
            timezone=self.timezone,
            discount=self.discount,
            minimum=self.minimum,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_experiment_schedule(code: str, title: str) -> FallbackExperimentSchedule:
    """Starts a fallback experiment schedule in status draft."""
    return FallbackExperimentSchedule(
        code=code,
        title=title,
        model_id="",
        quantity=0,
        priority=0,
        contact_email="",
        timezone="",
        discount=0.0,
        minimum=0.0,
        description="",
        status=FallbackExperimentScheduleStatus.DRAFT,
    )


class FallbackExperimentScheduleStore(Protocol):
    """Keeps fallback experiment schedules by code."""

    def find(self, code: str) -> FallbackExperimentSchedule | None: ...

    def save(self, item: FallbackExperimentSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackExperimentSchedule]: ...


@dataclass
class MemoryFallbackExperimentScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackExperimentSchedule]
    order: list[str]

    def find(self, code: str) -> FallbackExperimentSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackExperimentSchedule) -> None:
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

    def list(self) -> list[FallbackExperimentSchedule]:
        out: list[FallbackExperimentSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_experiment_schedule_store() -> FallbackExperimentScheduleStore:
    return MemoryFallbackExperimentScheduleStore(items={}, order=[])


@dataclass
class CachedFallbackExperimentScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackExperimentScheduleStore
    entries: dict[str, FallbackExperimentSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackExperimentSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackExperimentSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackExperimentSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackExperimentSchedule]:
        return self.inner.list()


def new_cached_fallback_experiment_schedule_store(
    inner: MemoryFallbackExperimentScheduleStore,
    ttl: int,
    clock: Clock,
) -> FallbackExperimentScheduleStore:
    return CachedFallbackExperimentScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackExperimentScheduleQuery:
    """Selects fallback experiment schedules. Empty fields match all."""

    title: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackExperimentSchedule) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackExperimentSchedule]) -> list[FallbackExperimentSchedule]:
        matched: list[FallbackExperimentSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_experiment_schedules(
    store: FallbackExperimentScheduleStore,
    query: FallbackExperimentScheduleQuery,
) -> list[FallbackExperimentSchedule]:
    return query.apply(store.list())


class FallbackExperimentScheduleModifier(Protocol):
    """One step of the fallback experiment schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackExperimentSchedule, value: float) -> float: ...


@dataclass
class MinimumFallbackExperimentScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackExperimentSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FallbackExperimentSchedulePriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: FallbackExperimentSchedule, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class RoundingFallbackExperimentScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackExperimentSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapFallbackExperimentScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackExperimentSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FallbackExperimentScheduleEngine:
    """Runs the fallback experiment schedule steps in order and keeps a trace of each."""

    steps: list[FallbackExperimentScheduleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FallbackExperimentSchedule) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackExperimentSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_fallback_experiment_schedule_engine() -> FallbackExperimentScheduleEngine:
    return FallbackExperimentScheduleEngine(
        steps=[MinimumFallbackExperimentScheduleAdjuster(minimum=19.9), FallbackExperimentSchedulePriorityOffsetAdjuster(weight=1.93), RoundingFallbackExperimentScheduleAdjuster(step=5.0), CapFallbackExperimentScheduleAdjuster(cap=42924.0)],
        trace=[],
        floor=4.0,
        ceiling=32910.5,
    )


def fallback_experiment_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.57
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def fallback_experiment_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def merge_fallback_experiment_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_experiment_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 92846.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 92846.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_weighted_experiment_drafts_for_schedule(items: list[WeightedExperimentDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_fallback_experiment_schedules_from_draft(
    items: list[WeightedExperimentDraft],
) -> list[FallbackExperimentSchedule]:
    out: list[FallbackExperimentSchedule] = []
    for item in items:
        derived = new_fallback_experiment_schedule(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def match_fallback_experiment_schedule(item: FallbackExperimentSchedule) -> str:
    return classify_batched_experiment_baseline(item.projected_exposure())
