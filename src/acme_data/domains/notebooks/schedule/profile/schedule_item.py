"""Schedule items: the record, its validation rules, stores, calculation, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.plan.cell_run_review import CellRunReview, cell_run_review_weight
from acme_data.domains.notebooks.notebook.estimate.notebook_entry import normalize_notebook_entry_code
from acme_data.domains.notebooks.notebook.estimate.notebook_plan import NotebookPlan
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class ScheduleItemStatus(StrEnum):
    """Where a schedule item is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ScheduleItem:
    """A schedule item as the schedule team keeps it."""

    code: str
    label: str
    currency: str
    null_ratio: float
    approved: bool
    created_at: int
    status: ScheduleItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleItemStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduleItemStatus) -> bool:
        match self.status:
            case ScheduleItemStatus.CREATED:
                return next_ == ScheduleItemStatus.RETIRED
            case ScheduleItemStatus.VALIDATED:
                return next_ == ScheduleItemStatus.RETIRED
            case ScheduleItemStatus.PUBLISHED:
                return next_ == ScheduleItemStatus.RETIRED
        return False

    def move_to(self, next_: ScheduleItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'schedule item'} {self.code}"

    def net_value(self) -> float:
        return round(self.null_ratio * float(self.created_at), 2)

    def copy(self) -> ScheduleItem:
        return ScheduleItem(
            code=self.code,
            label=self.label,
            currency=self.currency,
            null_ratio=self.null_ratio,
            approved=self.approved,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_schedule_item(code: str, label: str) -> ScheduleItem:
    """Starts a schedule item in status created."""
    return ScheduleItem(
        code=code,
        label=label,
        currency="",
        null_ratio=0.0,
        approved=False,
        created_at=0,
        status=ScheduleItemStatus.CREATED,
    )


class ScheduleItemRule(Protocol):
    """A rule a schedule item must pass. Check returns its problems, or none."""

    def check(self, item: ScheduleItem) -> list[str]: ...


@dataclass
class ScheduleItemCodePrefixRule:
    prefix: str

    def check(self, item: ScheduleItem) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduleItemCodeLengthRule:
    max_length: int

    def check(self, item: ScheduleItem) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleItemRequiredCurrencyRule:
    message: str

    def check(self, item: ScheduleItem) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleItemValidator:
    """Runs every rule of a schedule item."""

    rules: list[ScheduleItemRule]

    def validate(self, item: ScheduleItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduleItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduleItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_item_validator() -> ScheduleItemValidator:
    return ScheduleItemValidator(
        rules=[ScheduleItemCodePrefixRule(prefix="ACM"), ScheduleItemCodeLengthRule(max_length=3600), ScheduleItemRequiredCurrencyRule(message="schedule item needs a value")],
    )


class ScheduleItemStore(Protocol):
    """Keeps schedule items by code."""

    def find(self, code: str) -> ScheduleItem | None: ...

    def save(self, item: ScheduleItem) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduleItem]: ...


@dataclass
class MemoryScheduleItemStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduleItem]
    order: list[str]

    def find(self, code: str) -> ScheduleItem | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduleItem) -> None:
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

    def list(self) -> list[ScheduleItem]:
        out: list[ScheduleItem] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schedule_item_store() -> ScheduleItemStore:
    return MemoryScheduleItemStore(items={}, order=[])


@dataclass
class CachedScheduleItemStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduleItemStore
    entries: dict[str, ScheduleItem]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduleItem | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduleItem | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduleItem) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduleItem]:
        return self.inner.list()


def new_cached_schedule_item_store(inner: MemoryScheduleItemStore, ttl: int, clock: Clock) -> ScheduleItemStore:
    return CachedScheduleItemStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ScheduleItemQuery:
    """Selects schedule items. Empty fields match all."""

    label: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduleItem) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduleItem]) -> list[ScheduleItem]:
        matched: list[ScheduleItem] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schedule_items(store: ScheduleItemStore, query: ScheduleItemQuery) -> list[ScheduleItem]:
    return query.apply(store.list())


class ScheduleItemAdjuster(Protocol):
    """One step of the schedule item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduleItem, value: float) -> float: ...


@dataclass
class FlaggedScheduleItemAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduleItem, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduleItemCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: ScheduleItem, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class CapScheduleItemAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduleItem, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ScheduleItemEngine:
    """Runs the schedule item steps in order and keeps a trace of each."""

    steps: list[ScheduleItemAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduleItem) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduleItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_schedule_item_engine(flags: Registry) -> ScheduleItemEngine:
    return ScheduleItemEngine(
        steps=[FlaggedScheduleItemAdjuster(flags=flags, flag="schedule-item-legacy", percent=-2.1), ScheduleItemCreatedAtOffsetAdjuster(weight=1.47), CapScheduleItemAdjuster(cap=47795.0)],
        trace=[],
        floor=1.8,
        ceiling=5122.3,
    )


@dataclass
class ScheduleItemManager:
    """Moves schedule items through their life cycle and keeps a journal of what it did."""

    store: ScheduleItemStore
    validator: ScheduleItemValidator
    clock: Clock
    journal: list[str]
    engine: ScheduleItemEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule item {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduleItemStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule item {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduleItemStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule item {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_schedule_item_manager(store: ScheduleItemStore, clock: Clock, flags: Registry) -> ScheduleItemManager:
    return ScheduleItemManager(
        store=store,
        validator=default_schedule_item_validator(),
        clock=clock,
        journal=[],
        engine=default_schedule_item_engine(flags),
    )


def classify_schedule_item(score: float) -> str:
    """Names the band a schedule item score falls in."""
    if score < 21.1:
        return "elevated"
    if score < 34.0:
        return "low"
    if score < 64.2:
        return "critical"
    if score < 65.8:
        return "watch"
    return "high"


def schedule_item_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def summarize_notebook_plans_for_item(items: list[NotebookPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_schedule_items_from_plan(items: list[NotebookPlan]) -> list[ScheduleItem]:
    out: list[ScheduleItem] = []
    for item in items:
        derived = new_schedule_item(item.code + "-draft", item.label())
        out.append(derived)
    return out


def balance_schedule_item(item: ScheduleItem) -> str:
    return normalize_notebook_entry_code(item.code)


def summarize_cell_run_reviews_for_item(items: list[CellRunReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_schedule_items_from_review(items: list[CellRunReview]) -> list[ScheduleItem]:
    out: list[ScheduleItem] = []
    for item in items:
        derived = new_schedule_item(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def plan_schedule_item(item: ScheduleItem) -> float:
    return cell_run_review_weight(3, True)
