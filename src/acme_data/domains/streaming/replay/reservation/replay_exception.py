"""Replay exceptions: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ReplayExceptionStatus(StrEnum):
    """Where a replay exception is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ReplayException:
    """A replay exception as the replay team keeps it."""

    code: str
    name: str
    expires_at: int
    discount: float
    label: str
    capacity: int
    ceiling: float
    batch_size: int
    summary: str
    status: ReplayExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayExceptionStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ReplayExceptionStatus) -> bool:
        match self.status:
            case ReplayExceptionStatus.PLANNED:
                match next_:
                    case ReplayExceptionStatus.SCHEDULED | ReplayExceptionStatus.IN_PROGRESS:
                        return True
                return False
            case ReplayExceptionStatus.SCHEDULED:
                match next_:
                    case ReplayExceptionStatus.CANCELLED:
                        return True
                return False
            case ReplayExceptionStatus.IN_PROGRESS:
                return next_ == ReplayExceptionStatus.COMPLETED or next_ == ReplayExceptionStatus.CANCELLED
            case ReplayExceptionStatus.COMPLETED:
                match next_:
                    case ReplayExceptionStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ReplayExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_load(self) -> float:
        return round(self.ceiling * self.discount, 2)

    def copy(self) -> ReplayException:
        return ReplayException(
            code=self.code,
            name=self.name,
            expires_at=self.expires_at,
            discount=self.discount,
            label=self.label,
            capacity=self.capacity,
            ceiling=self.ceiling,
            batch_size=self.batch_size,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_replay_exception(code: str, name: str) -> ReplayException:
    """Starts a replay exception in status planned."""
    return ReplayException(
        code=code,
        name=name,
        expires_at=0,
        discount=0.0,
        label="",
        capacity=0,
        ceiling=0.0,
        batch_size=0,
        summary="",
        status=ReplayExceptionStatus.PLANNED,
    )


class ReplayExceptionRule(Protocol):
    """A rule a replay exception must pass. Check returns its problems, or none."""

    def check(self, item: ReplayException) -> list[str]: ...


@dataclass
class ReplayExceptionCodeLengthRule:
    max_length: int

    def check(self, item: ReplayException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayExceptionRequiredSummaryRule:
    message: str

    def check(self, item: ReplayException) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayExceptionCapacityRangeRule:
    min: int
    max: int

    def check(self, item: ReplayException) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class ReplayExceptionValidator:
    """Runs every rule of a replay exception."""

    rules: list[ReplayExceptionRule]

    def validate(self, item: ReplayException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ReplayException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ReplayException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_replay_exception_validator() -> ReplayExceptionValidator:
    return ReplayExceptionValidator(
        rules=[ReplayExceptionCodeLengthRule(max_length=32), ReplayExceptionRequiredSummaryRule(message="replay exception needs an entry"), ReplayExceptionCapacityRangeRule(min=80, max=80)],
    )


class ReplayExceptionStore(Protocol):
    """Keeps replay exceptions by code."""

    def find(self, code: str) -> ReplayException | None: ...

    def save(self, item: ReplayException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ReplayException]: ...


@dataclass
class MemoryReplayExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ReplayException]
    order: list[str]

    def find(self, code: str) -> ReplayException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ReplayException) -> None:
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

    def list(self) -> list[ReplayException]:
        out: list[ReplayException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_replay_exception_store() -> ReplayExceptionStore:
    return MemoryReplayExceptionStore(items={}, order=[])


@dataclass
class CachedReplayExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryReplayExceptionStore
    entries: dict[str, ReplayException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ReplayException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ReplayException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ReplayException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ReplayException]:
        return self.inner.list()


def new_cached_replay_exception_store(
    inner: MemoryReplayExceptionStore,
    ttl: int,
    clock: Clock,
) -> ReplayExceptionStore:
    return CachedReplayExceptionStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ReplayExceptionQuery:
    """Selects replay exceptions. Empty fields match all."""

    name: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ReplayException) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ReplayException]) -> list[ReplayException]:
        matched: list[ReplayException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_replay_exceptions(store: ReplayExceptionStore, query: ReplayExceptionQuery) -> list[ReplayException]:
    return query.apply(store.list())


class ReplayExceptionStep(Protocol):
    """One step of the replay exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ReplayException, value: float) -> float: ...


@dataclass
class CapReplayExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ReplayException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredReplayExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ReplayException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentReplayExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ReplayException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingReplayExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ReplayException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ReplayExceptionDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: ReplayException, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class ReplayExceptionEngine:
    """Runs the replay exception steps in order and keeps a trace of each."""

    steps: list[ReplayExceptionStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ReplayException) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ReplayException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_replay_exception_engine() -> ReplayExceptionEngine:
    return ReplayExceptionEngine(
        steps=[CapReplayExceptionAdjuster(cap=45900.0), TieredReplayExceptionAdjuster(bounds=[3316.0, 9706.0], rates=[0.94, 0.87]), PercentReplayExceptionAdjuster(percent=-7.9), RoundingReplayExceptionAdjuster(step=0.5), ReplayExceptionDiscountOffsetAdjuster(weight=1.43)],
        trace=[],
        floor=3.3,
        ceiling=63119.8,
    )


@dataclass
class ReplayExceptionView:
    """How screens and exports show a replay exception."""

    code: str
    name_text: str
    expires_at: str
    discount: str
    label: str
    capacity: str
    ceiling_text: str
    batch_size: str
    summary: str
    status_label: str


def to_replay_exception_view(item: ReplayException) -> ReplayExceptionView:
    return ReplayExceptionView(
        code=item.code,
        name_text=truncate(item.name, 64),
        expires_at=str(item.expires_at),
        discount=format(item.discount, ".2f"),
        label=item.label,
        capacity=str(item.capacity),
        ceiling_text=format(item.ceiling, ".2f"),
        batch_size=str(item.batch_size),
        summary=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_replay_exception_views(items: list[ReplayException]) -> list[ReplayExceptionView]:
    views: list[ReplayExceptionView] = []
    for item in items:
        views.append(to_replay_exception_view(item))
    return views


def sum_replay_exception_view(view: ReplayExceptionView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_discount = float(view.discount)
    parsed_capacity = int(view.capacity)
    return float(parsed_expires_at) + parsed_discount + float(parsed_capacity)


@dataclass
class ReplayExceptionReport:
    """Totals of replay exceptions by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_replay_exception_report(title: str, items: list[ReplayException], clock: Clock) -> ReplayExceptionReport:
    groups: dict[str, list[ReplayException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ReplayException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return ReplayExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ReplayExceptionService:
    """Moves replay exceptions through their life cycle and keeps a journal of what it did."""

    store: ReplayExceptionStore
    validator: ReplayExceptionValidator
    clock: Clock
    journal: list[str]
    engine: ReplayExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(ReplayExceptionStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ReplayExceptionStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay exception {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_replay_exception_service(store: ReplayExceptionStore, clock: Clock) -> ReplayExceptionService:
    return ReplayExceptionService(
        store=store,
        validator=default_replay_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_replay_exception_engine(),
    )


def merge_replay_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_replay_exception_code(code: str) -> str:
    """Puts a replay exception code in its canonical RE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RE-"):
        return clean
    return f"RE-{clean.replace(' ', '-')}"
