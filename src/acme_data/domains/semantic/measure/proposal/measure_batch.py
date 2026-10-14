"""Measure batches: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MeasureBatchStatus(StrEnum):
    """Where a measure batch is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class MeasureBatch:
    """A measure batch. Its code is unique within a tenant."""

    code: str
    title: str
    ends_at: int
    expires_at: int
    phone: str
    ratio: float
    category: str
    accuracy: float
    batch_size: int
    pinned: bool
    window_days: int
    status: MeasureBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureBatchStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: MeasureBatchStatus) -> bool:
        match self.status:
            case MeasureBatchStatus.PROPOSED:
                match next_:
                    case MeasureBatchStatus.APPROVED:
                        return True
                return False
            case MeasureBatchStatus.APPROVED:
                return next_ == MeasureBatchStatus.WITHDRAWN
            case MeasureBatchStatus.REJECTED:
                match next_:
                    case MeasureBatchStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: MeasureBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_volume(self) -> float:
        return round(float(self.ends_at) + float(self.batch_size), 2)

    def copy(self) -> MeasureBatch:
        return MeasureBatch(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            expires_at=self.expires_at,
            phone=self.phone,
            ratio=self.ratio,
            category=self.category,
            accuracy=self.accuracy,
            batch_size=self.batch_size,
            pinned=self.pinned,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_measure_batch(code: str, title: str) -> MeasureBatch:
    """Starts a measure batch in status proposed."""
    return MeasureBatch(
        code=code,
        title=title,
        ends_at=0,
        expires_at=0,
        phone="",
        ratio=0.0,
        category="",
        accuracy=0.0,
        batch_size=0,
        pinned=False,
        window_days=0,
        status=MeasureBatchStatus.PROPOSED,
    )


class MeasureBatchRule(Protocol):
    """A rule a measure batch must pass. Check returns its problems, or none."""

    def check(self, item: MeasureBatch) -> list[str]: ...


@dataclass
class MeasureBatchRequiredCategoryRule:
    message: str

    def check(self, item: MeasureBatch) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureBatchTitleLengthRule:
    max_length: int

    def check(self, item: MeasureBatch) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureBatchRequiredPhoneRule:
    message: str

    def check(self, item: MeasureBatch) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureBatchRatioRangeRule:
    min: float
    max: float

    def check(self, item: MeasureBatch) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MeasureBatchEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: MeasureBatch) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class MeasureBatchValidator:
    """Runs every rule of a measure batch."""

    rules: list[MeasureBatchRule]

    def validate(self, item: MeasureBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MeasureBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_batch_validator() -> MeasureBatchValidator:
    return MeasureBatchValidator(
        rules=[MeasureBatchRequiredCategoryRule(message="measure batch needs an entry"), MeasureBatchTitleLengthRule(max_length=1000), MeasureBatchRequiredPhoneRule(message="measure batch needs this field"), MeasureBatchRatioRangeRule(min=1.3, max=4351.2), MeasureBatchEndsAtRangeRule(min=120, max=120)],
    )


class MeasureBatchStore(Protocol):
    """Keeps measure batches by code."""

    def find(self, code: str) -> MeasureBatch | None: ...

    def save(self, item: MeasureBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MeasureBatch]: ...


@dataclass
class MemoryMeasureBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MeasureBatch]
    order: list[str]

    def find(self, code: str) -> MeasureBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MeasureBatch) -> None:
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

    def list(self) -> list[MeasureBatch]:
        out: list[MeasureBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_measure_batch_store() -> MeasureBatchStore:
    return MemoryMeasureBatchStore(items={}, order=[])


@dataclass
class CachedMeasureBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMeasureBatchStore
    entries: dict[str, MeasureBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MeasureBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MeasureBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MeasureBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MeasureBatch]:
        return self.inner.list()


def new_cached_measure_batch_store(inner: MemoryMeasureBatchStore, ttl: int, clock: Clock) -> MeasureBatchStore:
    return CachedMeasureBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MeasureBatchQuery:
    """Selects measure batches. Empty fields match all."""

    category: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: MeasureBatch) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MeasureBatch]) -> list[MeasureBatch]:
        matched: list[MeasureBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_measure_batches(store: MeasureBatchStore, query: MeasureBatchQuery) -> list[MeasureBatch]:
    return query.apply(store.list())


@dataclass
class MeasureBatchView:
    """How screens and exports show a measure batch."""

    code: str
    title: str
    ends_at: str
    expires_at: str
    phone: str
    ratio: str
    category: str
    accuracy_text: str
    batch_size: str
    pinned: str
    window_days_text: str
    status_label: str


def to_measure_batch_view(item: MeasureBatch) -> MeasureBatchView:
    return MeasureBatchView(
        code=item.code,
        title=item.title,
        ends_at=str(item.ends_at),
        expires_at=str(item.expires_at),
        phone=truncate(item.phone, 40),
        ratio=format(item.ratio, ".2f"),
        category=truncate(item.category, 64),
        accuracy_text=format(item.accuracy, ".2f"),
        batch_size=str(item.batch_size),
        pinned=f"{item.pinned}",
        window_days_text=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_measure_batch_views(items: list[MeasureBatch]) -> list[MeasureBatchView]:
    views: list[MeasureBatchView] = []
    for item in items:
        views.append(to_measure_batch_view(item))
    return views


def sum_measure_batch_view(view: MeasureBatchView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_expires_at = int(view.expires_at)
    parsed_ratio = float(view.ratio)
    return float(parsed_ends_at) + float(parsed_expires_at) + parsed_ratio


@dataclass
class MeasureBatchReport:
    """Totals of measure batches by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_measure_batch_report(title: str, items: list[MeasureBatch], clock: Clock) -> MeasureBatchReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return MeasureBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class MeasureBatchWorkflow:
    """Moves measure batches through their life cycle and keeps a journal of what it did."""

    store: MeasureBatchStore
    validator: MeasureBatchValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(MeasureBatchStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MeasureBatchStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_measure_batch_workflow(store: MeasureBatchStore, clock: Clock) -> MeasureBatchWorkflow:
    return MeasureBatchWorkflow(store=store, validator=default_measure_batch_validator(), clock=clock, journal=[])


def measure_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 13077.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 13077.0:
            break
        spent += amount
        accepted += 1
    return accepted


def measure_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.66
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def measure_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
