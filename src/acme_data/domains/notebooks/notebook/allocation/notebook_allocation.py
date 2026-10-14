"""Notebook allocations: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class NotebookAllocationStatus(StrEnum):
    """Where a notebook allocation is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class NotebookAllocation:
    """The record of a notebook allocation and its current status."""

    code: str
    title: str
    ceiling: float
    discount: float
    updated_at: int
    window_days: int
    job_id: str
    timezone: str
    archived: bool
    phone: str
    status: NotebookAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookAllocationStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: NotebookAllocationStatus) -> bool:
        match self.status:
            case NotebookAllocationStatus.NEW:
                return next_ == NotebookAllocationStatus.FAILED
            case NotebookAllocationStatus.QUEUED:
                match next_:
                    case NotebookAllocationStatus.RUNNING:
                        return True
                return False
            case NotebookAllocationStatus.RUNNING:
                return next_ == NotebookAllocationStatus.FAILED
            case NotebookAllocationStatus.DONE:
                match next_:
                    case NotebookAllocationStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: NotebookAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_value(self) -> float:
        return round(self.ceiling - self.discount, 2)

    def copy(self) -> NotebookAllocation:
        return NotebookAllocation(
            code=self.code,
            title=self.title,
            ceiling=self.ceiling,
            discount=self.discount,
            updated_at=self.updated_at,
            window_days=self.window_days,
            job_id=self.job_id,
            timezone=self.timezone,
            archived=self.archived,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_notebook_allocation(code: str, title: str) -> NotebookAllocation:
    """Starts a notebook allocation in status new."""
    return NotebookAllocation(
        code=code,
        title=title,
        ceiling=0.0,
        discount=0.0,
        updated_at=0,
        window_days=0,
        job_id="",
        timezone="",
        archived=False,
        phone="",
        status=NotebookAllocationStatus.NEW,
    )


class NotebookAllocationRule(Protocol):
    """A rule a notebook allocation must pass. Check returns its problems, or none."""

    def check(self, item: NotebookAllocation) -> list[str]: ...


@dataclass
class NotebookAllocationAllowedTitleRule:
    allowed: list[str]

    def check(self, item: NotebookAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is below minimum"]
        return []


@dataclass
class NotebookAllocationTitleLengthRule:
    max_length: int

    def check(self, item: NotebookAllocation) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookAllocationRequiredJobIdRule:
    message: str

    def check(self, item: NotebookAllocation) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookAllocationTimezoneLengthRule:
    max_length: int

    def check(self, item: NotebookAllocation) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookAllocationValidator:
    """Runs every rule of a notebook allocation."""

    rules: list[NotebookAllocationRule]

    def validate(self, item: NotebookAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: NotebookAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_allocation_validator() -> NotebookAllocationValidator:
    return NotebookAllocationValidator(
        rules=[NotebookAllocationAllowedTitleRule(allowed=["regional", "rolling", "tiered"]), NotebookAllocationTitleLengthRule(max_length=64), NotebookAllocationRequiredJobIdRule(message="notebook allocation needs a value"), NotebookAllocationTimezoneLengthRule(max_length=1000)],
    )


class NotebookAllocationStore(Protocol):
    """Keeps notebook allocations by code."""

    def find(self, code: str) -> NotebookAllocation | None: ...

    def save(self, item: NotebookAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookAllocation]: ...


@dataclass
class MemoryNotebookAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookAllocation]
    order: list[str]

    def find(self, code: str) -> NotebookAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookAllocation) -> None:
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

    def list(self) -> list[NotebookAllocation]:
        out: list[NotebookAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_allocation_store() -> NotebookAllocationStore:
    return MemoryNotebookAllocationStore(items={}, order=[])


@dataclass
class CachedNotebookAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookAllocationStore
    entries: dict[str, NotebookAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookAllocation]:
        return self.inner.list()


def new_cached_notebook_allocation_store(
    inner: MemoryNotebookAllocationStore,
    ttl: int,
    clock: Clock,
) -> NotebookAllocationStore:
    return CachedNotebookAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class NotebookAllocationQuery:
    """Selects notebook allocations. Empty fields match all."""

    title: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookAllocation) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookAllocation]) -> list[NotebookAllocation]:
        matched: list[NotebookAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_allocations(
    store: NotebookAllocationStore,
    query: NotebookAllocationQuery,
) -> list[NotebookAllocation]:
    return query.apply(store.list())


class NotebookAllocationStep(Protocol):
    """One step of the notebook allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: NotebookAllocation, value: float) -> float: ...


@dataclass
class NotebookAllocationUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: NotebookAllocation, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class RoundingNotebookAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: NotebookAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredNotebookAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: NotebookAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapNotebookAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: NotebookAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentNotebookAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: NotebookAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NotebookAllocationEngine:
    """Runs the notebook allocation steps in order and keeps a trace of each."""

    steps: list[NotebookAllocationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: NotebookAllocation) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[NotebookAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_notebook_allocation_engine() -> NotebookAllocationEngine:
    return NotebookAllocationEngine(
        steps=[NotebookAllocationUpdatedAtOffsetAdjuster(weight=0.79), RoundingNotebookAllocationAdjuster(step=0.1), TieredNotebookAllocationAdjuster(bounds=[2806.0, 3204.0, 7179.0, 8767.0], rates=[1.17, 1.19, 0.88, 1.15]), CapNotebookAllocationAdjuster(cap=49194.0), PercentNotebookAllocationAdjuster(percent=-13.1)],
        trace=[],
        floor=3.7,
        ceiling=70845.1,
    )


@dataclass
class NotebookAllocationView:
    """How screens and exports show a notebook allocation."""

    code: str
    title_text: str
    ceiling_text: str
    discount_text: str
    updated_at: str
    window_days: str
    job_id_text: str
    timezone_text: str
    archived: str
    phone: str
    status_label: str


def to_notebook_allocation_view(item: NotebookAllocation) -> NotebookAllocationView:
    return NotebookAllocationView(
        code=truncate(item.code, 80),
        title_text=truncate(item.title, 80),
        ceiling_text=format(item.ceiling, ".2f"),
        discount_text=format(item.discount, ".2f"),
        updated_at=str(item.updated_at),
        window_days=str(item.window_days),
        job_id_text=item.job_id,
        timezone_text=item.timezone,
        archived=f"{item.archived}",
        phone=truncate(item.phone, 64),
        status_label=f"{item.status}".upper(),
    )


def to_notebook_allocation_views(items: list[NotebookAllocation]) -> list[NotebookAllocationView]:
    views: list[NotebookAllocationView] = []
    for item in items:
        views.append(to_notebook_allocation_view(item))
    return views


def sum_notebook_allocation_view(view: NotebookAllocationView) -> float:
    parsed_ceiling = float(view.ceiling_text)
    parsed_discount = float(view.discount_text)
    parsed_updated_at = int(view.updated_at)
    return parsed_ceiling + parsed_discount + float(parsed_updated_at)


@dataclass
class NotebookAllocationDesk:
    """Moves notebook allocations through their life cycle and keeps a journal of what it did."""

    store: NotebookAllocationStore
    validator: NotebookAllocationValidator
    clock: Clock
    journal: list[str]
    engine: NotebookAllocationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(NotebookAllocationStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(NotebookAllocationStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook allocation {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_notebook_allocation_desk(store: NotebookAllocationStore, clock: Clock) -> NotebookAllocationDesk:
    return NotebookAllocationDesk(
        store=store,
        validator=default_notebook_allocation_validator(),
        clock=clock,
        journal=[],
        engine=default_notebook_allocation_engine(),
    )


def notebook_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def classify_notebook_allocation(score: float) -> str:
    """Names the band a notebook allocation score falls in."""
    if score < 3.2:
        return "elevated"
    if score < 61.0:
        return "ok"
    if score < 61.6:
        return "minimal"
    return "critical"
