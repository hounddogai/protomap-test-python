"""Exposure assignments: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ExposureAssignmentStatus(StrEnum):
    """Where a exposure assignment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ExposureAssignment:
    """A exposure assignment. Its code is unique within a tenant."""

    code: str
    title: str
    phone: str
    capacity: int
    schema_version: int
    channel: str
    discount: float
    sequence: int
    status: ExposureAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureAssignmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ExposureAssignmentStatus) -> bool:
        match self.status:
            case ExposureAssignmentStatus.PLANNED:
                return next_ == ExposureAssignmentStatus.SCHEDULED or next_ == ExposureAssignmentStatus.IN_PROGRESS
            case ExposureAssignmentStatus.SCHEDULED:
                return next_ == ExposureAssignmentStatus.COMPLETED
            case ExposureAssignmentStatus.IN_PROGRESS:
                match next_:
                    case ExposureAssignmentStatus.COMPLETED | ExposureAssignmentStatus.CANCELLED:
                        return True
                return False
            case ExposureAssignmentStatus.COMPLETED:
                return next_ == ExposureAssignmentStatus.CANCELLED
        return False

    def move_to(self, next_: ExposureAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_value(self) -> float:
        return round(float(self.sequence) * float(self.schema_version), 2)

    def copy(self) -> ExposureAssignment:
        return ExposureAssignment(
            code=self.code,
            title=self.title,
            phone=self.phone,
            capacity=self.capacity,
            schema_version=self.schema_version,
            channel=self.channel,
            discount=self.discount,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_exposure_assignment(code: str, title: str) -> ExposureAssignment:
    """Starts a exposure assignment in status planned."""
    return ExposureAssignment(
        code=code,
        title=title,
        phone="",
        capacity=0,
        schema_version=0,
        channel="",
        discount=0.0,
        sequence=0,
        status=ExposureAssignmentStatus.PLANNED,
    )


class ExposureAssignmentStore(Protocol):
    """Keeps exposure assignments by code."""

    def find(self, code: str) -> ExposureAssignment | None: ...

    def save(self, item: ExposureAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExposureAssignment]: ...


@dataclass
class MemoryExposureAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExposureAssignment]
    order: list[str]

    def find(self, code: str) -> ExposureAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExposureAssignment) -> None:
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

    def list(self) -> list[ExposureAssignment]:
        out: list[ExposureAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_exposure_assignment_store() -> ExposureAssignmentStore:
    return MemoryExposureAssignmentStore(items={}, order=[])


@dataclass
class CachedExposureAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExposureAssignmentStore
    entries: dict[str, ExposureAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExposureAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExposureAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExposureAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExposureAssignment]:
        return self.inner.list()


def new_cached_exposure_assignment_store(
    inner: MemoryExposureAssignmentStore,
    ttl: int,
    clock: Clock,
) -> ExposureAssignmentStore:
    return CachedExposureAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ExposureAssignmentQuery:
    """Selects exposure assignments. Empty fields match all."""

    channel: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExposureAssignment) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExposureAssignment]) -> list[ExposureAssignment]:
        matched: list[ExposureAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_exposure_assignments(
    store: ExposureAssignmentStore,
    query: ExposureAssignmentQuery,
) -> list[ExposureAssignment]:
    return query.apply(store.list())


class ExposureAssignmentFactor(Protocol):
    """One step of the exposure assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExposureAssignment, value: float) -> float: ...


@dataclass
class CapExposureAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExposureAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumExposureAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExposureAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingExposureAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExposureAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ExposureAssignmentEngine:
    """Runs the exposure assignment steps in order and keeps a trace of each."""

    steps: list[ExposureAssignmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ExposureAssignment) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExposureAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_exposure_assignment_engine() -> ExposureAssignmentEngine:
    return ExposureAssignmentEngine(
        steps=[CapExposureAssignmentAdjuster(cap=4268.0), MinimumExposureAssignmentAdjuster(minimum=15.6), RoundingExposureAssignmentAdjuster(step=0.1)],
        trace=[],
        floor=1.6,
        ceiling=84053.2,
    )


@dataclass
class ExposureAssignmentView:
    """How screens and exports show a exposure assignment."""

    code: str
    title: str
    phone: str
    capacity: str
    schema_version: str
    channel: str
    discount_text: str
    sequence: str
    status_label: str


def to_exposure_assignment_view(item: ExposureAssignment) -> ExposureAssignmentView:
    return ExposureAssignmentView(
        code=truncate(item.code, 64),
        title=truncate(item.title, 80),
        phone=truncate(item.phone, 64),
        capacity=str(item.capacity),
        schema_version=str(item.schema_version),
        channel=item.channel,
        discount_text=format(item.discount, ".2f"),
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_exposure_assignment_views(items: list[ExposureAssignment]) -> list[ExposureAssignmentView]:
    views: list[ExposureAssignmentView] = []
    for item in items:
        views.append(to_exposure_assignment_view(item))
    return views


def sum_exposure_assignment_view(view: ExposureAssignmentView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_schema_version = int(view.schema_version)
    parsed_discount = float(view.discount_text)
    return float(parsed_capacity) + float(parsed_schema_version) + parsed_discount


@dataclass
class ExposureAssignmentReport:
    """Totals of exposure assignments by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_exposure_assignment_report(
    title: str,
    items: list[ExposureAssignment],
    clock: Clock,
) -> ExposureAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return ExposureAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def exposure_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 95901.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 95901.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_exposure_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def exposure_assignment_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def exposure_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600
