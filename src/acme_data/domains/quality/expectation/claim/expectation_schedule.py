"""Expectation schedules: the record, its stores, calculation, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.slot.rule_set_slot import RuleSetSlot
from acme_data.domains.quality.rule_set.slot.rule_set_target import normalize_rule_set_target_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class ExpectationScheduleStatus(StrEnum):
    """Where a expectation schedule is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ExpectationSchedule:
    """A expectation schedule as the expectation team keeps it."""

    code: str
    title: str
    contact_email: str
    weight: float
    summary: str
    visible: bool
    amount: float
    accuracy: float
    cost: float
    attempts: int
    timezone: str
    status: ExpectationScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationScheduleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ExpectationScheduleStatus) -> bool:
        match self.status:
            case ExpectationScheduleStatus.PLANNED:
                return next_ == ExpectationScheduleStatus.COMPLETED
            case ExpectationScheduleStatus.SCHEDULED:
                match next_:
                    case ExpectationScheduleStatus.COMPLETED | ExpectationScheduleStatus.CANCELLED:
                        return True
                return False
            case ExpectationScheduleStatus.IN_PROGRESS:
                return next_ == ExpectationScheduleStatus.COMPLETED or next_ == ExpectationScheduleStatus.CANCELLED
            case ExpectationScheduleStatus.COMPLETED:
                match next_:
                    case ExpectationScheduleStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ExpectationScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'expectation schedule'} {self.code}"

    def projected_volume(self) -> float:
        return round(float(self.attempts) + self.weight, 2)

    def copy(self) -> ExpectationSchedule:
        return ExpectationSchedule(
            code=self.code,
            title=self.title,
            contact_email=self.contact_email,
            weight=self.weight,
            summary=self.summary,
            visible=self.visible,
            amount=self.amount,
            accuracy=self.accuracy,
            cost=self.cost,
            attempts=self.attempts,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_expectation_schedule(code: str, title: str) -> ExpectationSchedule:
    """Starts a expectation schedule in status planned."""
    return ExpectationSchedule(
        code=code,
        title=title,
        contact_email="",
        weight=0.0,
        summary="",
        visible=False,
        amount=0.0,
        accuracy=0.0,
        cost=0.0,
        attempts=0,
        timezone="",
        status=ExpectationScheduleStatus.PLANNED,
    )


class ExpectationScheduleStore(Protocol):
    """Keeps expectation schedules by code."""

    def find(self, code: str) -> ExpectationSchedule | None: ...

    def save(self, item: ExpectationSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExpectationSchedule]: ...


@dataclass
class MemoryExpectationScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExpectationSchedule]
    order: list[str]

    def find(self, code: str) -> ExpectationSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExpectationSchedule) -> None:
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

    def list(self) -> list[ExpectationSchedule]:
        out: list[ExpectationSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_expectation_schedule_store() -> ExpectationScheduleStore:
    return MemoryExpectationScheduleStore(items={}, order=[])


@dataclass
class CachedExpectationScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExpectationScheduleStore
    entries: dict[str, ExpectationSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExpectationSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExpectationSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExpectationSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExpectationSchedule]:
        return self.inner.list()


def new_cached_expectation_schedule_store(
    inner: MemoryExpectationScheduleStore,
    ttl: int,
    clock: Clock,
) -> ExpectationScheduleStore:
    return CachedExpectationScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ExpectationScheduleQuery:
    """Selects expectation schedules. Empty fields match all."""

    title: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExpectationSchedule) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExpectationSchedule]) -> list[ExpectationSchedule]:
        matched: list[ExpectationSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_expectation_schedules(
    store: ExpectationScheduleStore,
    query: ExpectationScheduleQuery,
) -> list[ExpectationSchedule]:
    return query.apply(store.list())


class ExpectationScheduleStep(Protocol):
    """One step of the expectation schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExpectationSchedule, value: float) -> float: ...


@dataclass
class CapExpectationScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExpectationSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingExpectationScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExpectationSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ExpectationScheduleWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: ExpectationSchedule, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class PercentExpectationScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExpectationSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExpectationScheduleEngine:
    """Runs the expectation schedule steps in order and keeps a trace of each."""

    steps: list[ExpectationScheduleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ExpectationSchedule) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExpectationSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_expectation_schedule_engine() -> ExpectationScheduleEngine:
    return ExpectationScheduleEngine(
        steps=[CapExpectationScheduleAdjuster(cap=44522.0), RoundingExpectationScheduleAdjuster(step=1.0), ExpectationScheduleWeightOffsetAdjuster(weight=0.59), PercentExpectationScheduleAdjuster(percent=23.1)],
        trace=[],
        floor=3.1,
        ceiling=79577.7,
    )


@dataclass
class ExpectationScheduleView:
    """How screens and exports show a expectation schedule."""

    code: str
    title: str
    contact_email_text: str
    weight: str
    summary: str
    visible: str
    amount: str
    accuracy_text: str
    cost: str
    attempts: str
    timezone: str
    status_label: str


def to_expectation_schedule_view(item: ExpectationSchedule) -> ExpectationScheduleView:
    return ExpectationScheduleView(
        code=item.code,
        title=item.title,
        contact_email_text=item.contact_email,
        weight=format(item.weight, ".2f"),
        summary=item.summary,
        visible=f"{item.visible}",
        amount=format(item.amount, ".2f"),
        accuracy_text=format(item.accuracy, ".2f"),
        cost=format(item.cost, ".2f"),
        attempts=str(item.attempts),
        timezone=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_expectation_schedule_views(items: list[ExpectationSchedule]) -> list[ExpectationScheduleView]:
    views: list[ExpectationScheduleView] = []
    for item in items:
        views.append(to_expectation_schedule_view(item))
    return views


def sum_expectation_schedule_view(view: ExpectationScheduleView) -> float:
    parsed_weight = float(view.weight)
    parsed_amount = float(view.amount)
    parsed_accuracy = float(view.accuracy_text)
    return parsed_weight + parsed_amount + parsed_accuracy


def normalize_expectation_schedule_code(code: str) -> str:
    """Puts a expectation schedule code in its canonical ES- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ES-"):
        return clean
    return f"ES-{clean.replace(' ', '-')}"


def expectation_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def merge_expectation_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_rule_set_slots_for_schedule(items: list[RuleSetSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_expectation_schedules_from_slot(items: list[RuleSetSlot]) -> list[ExpectationSchedule]:
    out: list[ExpectationSchedule] = []
    for item in items:
        derived = new_expectation_schedule(item.code + "-next", item.label())
        out.append(derived)
    return out


def normalize_expectation_schedule(item: ExpectationSchedule) -> str:
    return normalize_rule_set_target_code(item.code)
