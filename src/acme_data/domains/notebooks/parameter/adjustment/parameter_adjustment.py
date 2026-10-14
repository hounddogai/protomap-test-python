"""Parameter adjustments: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ParameterAdjustmentStatus(StrEnum):
    """Where a parameter adjustment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ParameterAdjustment:
    """A parameter adjustment. Its code is unique within a tenant."""

    code: str
    title: str
    partition: str
    segment: str
    floor_value: float
    status: ParameterAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterAdjustmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ParameterAdjustmentStatus) -> bool:
        match self.status:
            case ParameterAdjustmentStatus.IDLE:
                return next_ == ParameterAdjustmentStatus.WARMING or next_ == ParameterAdjustmentStatus.READY
            case ParameterAdjustmentStatus.WARMING:
                match next_:
                    case ParameterAdjustmentStatus.READY | ParameterAdjustmentStatus.STOPPED:
                        return True
                return False
            case ParameterAdjustmentStatus.READY:
                return next_ == ParameterAdjustmentStatus.DRAINING or next_ == ParameterAdjustmentStatus.STOPPED
            case ParameterAdjustmentStatus.DRAINING:
                return next_ == ParameterAdjustmentStatus.STOPPED
        return False

    def move_to(self, next_: ParameterAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return self.floor_value

    def copy(self) -> ParameterAdjustment:
        return ParameterAdjustment(
            code=self.code,
            title=self.title,
            partition=self.partition,
            segment=self.segment,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_parameter_adjustment(code: str, title: str) -> ParameterAdjustment:
    """Starts a parameter adjustment in status idle."""
    return ParameterAdjustment(
        code=code,
        title=title,
        partition="",
        segment="",
        floor_value=0.0,
        status=ParameterAdjustmentStatus.IDLE,
    )


class ParameterAdjustmentRule(Protocol):
    """A rule a parameter adjustment must pass. Check returns its problems, or none."""

    def check(self, item: ParameterAdjustment) -> list[str]: ...


@dataclass
class ParameterAdjustmentRequiredSegmentRule:
    message: str

    def check(self, item: ParameterAdjustment) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterAdjustmentRequiredTitleRule:
    message: str

    def check(self, item: ParameterAdjustment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterAdjustmentPartitionLengthRule:
    max_length: int

    def check(self, item: ParameterAdjustment) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterAdjustmentSegmentLengthRule:
    max_length: int

    def check(self, item: ParameterAdjustment) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterAdjustmentValidator:
    """Runs every rule of a parameter adjustment."""

    rules: list[ParameterAdjustmentRule]

    def validate(self, item: ParameterAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ParameterAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ParameterAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_parameter_adjustment_validator() -> ParameterAdjustmentValidator:
    return ParameterAdjustmentValidator(
        rules=[ParameterAdjustmentRequiredSegmentRule(message="parameter adjustment needs an entry"), ParameterAdjustmentRequiredTitleRule(message="parameter adjustment needs this field"), ParameterAdjustmentPartitionLengthRule(max_length=3600), ParameterAdjustmentSegmentLengthRule(max_length=3600)],
    )


class ParameterAdjustmentStore(Protocol):
    """Keeps parameter adjustments by code."""

    def find(self, code: str) -> ParameterAdjustment | None: ...

    def save(self, item: ParameterAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ParameterAdjustment]: ...


@dataclass
class MemoryParameterAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ParameterAdjustment]
    order: list[str]

    def find(self, code: str) -> ParameterAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ParameterAdjustment) -> None:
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

    def list(self) -> list[ParameterAdjustment]:
        out: list[ParameterAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_parameter_adjustment_store() -> ParameterAdjustmentStore:
    return MemoryParameterAdjustmentStore(items={}, order=[])


@dataclass
class CachedParameterAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryParameterAdjustmentStore
    entries: dict[str, ParameterAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ParameterAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ParameterAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ParameterAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ParameterAdjustment]:
        return self.inner.list()


def new_cached_parameter_adjustment_store(
    inner: MemoryParameterAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> ParameterAdjustmentStore:
    return CachedParameterAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ParameterAdjustmentQuery:
    """Selects parameter adjustments. Empty fields match all."""

    segment: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: ParameterAdjustment) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ParameterAdjustment]) -> list[ParameterAdjustment]:
        matched: list[ParameterAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_parameter_adjustments(
    store: ParameterAdjustmentStore,
    query: ParameterAdjustmentQuery,
) -> list[ParameterAdjustment]:
    return query.apply(store.list())


class ParameterAdjustmentStep(Protocol):
    """One step of the parameter adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ParameterAdjustment, value: float) -> float: ...


@dataclass
class RoundingParameterAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ParameterAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapParameterAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ParameterAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SegmentParameterAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: ParameterAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ParameterAdjustmentFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: ParameterAdjustment, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class PercentParameterAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ParameterAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ParameterAdjustmentEngine:
    """Runs the parameter adjustment steps in order and keeps a trace of each."""

    steps: list[ParameterAdjustmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ParameterAdjustment) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ParameterAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_parameter_adjustment_engine() -> ParameterAdjustmentEngine:
    return ParameterAdjustmentEngine(
        steps=[RoundingParameterAdjustmentAdjuster(step=0.5), CapParameterAdjustmentAdjuster(cap=42662.0), SegmentParameterAdjustmentAdjuster(factors={"retail": 1.13, "west": 0.91}), ParameterAdjustmentFloorValueOffsetAdjuster(weight=1.43), PercentParameterAdjustmentAdjuster(percent=-11.3)],
        trace=[],
        floor=0.5,
        ceiling=41959.3,
    )


@dataclass
class ParameterAdjustmentView:
    """How screens and exports show a parameter adjustment."""

    code_text: str
    title_text: str
    partition: str
    segment: str
    floor_value: str
    status_label: str


def to_parameter_adjustment_view(item: ParameterAdjustment) -> ParameterAdjustmentView:
    return ParameterAdjustmentView(
        code_text=item.code,
        title_text=item.title,
        partition=item.partition,
        segment=item.segment,
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_parameter_adjustment_views(items: list[ParameterAdjustment]) -> list[ParameterAdjustmentView]:
    views: list[ParameterAdjustmentView] = []
    for item in items:
        views.append(to_parameter_adjustment_view(item))
    return views


def sum_parameter_adjustment_view(view: ParameterAdjustmentView) -> float:
    parsed_floor_value = float(view.floor_value)
    return parsed_floor_value


@dataclass
class ParameterAdjustmentReport:
    """Totals of parameter adjustments by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_parameter_adjustment_report(
    title: str,
    items: list[ParameterAdjustment],
    clock: Clock,
) -> ParameterAdjustmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ParameterAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ParameterAdjustmentDesk:
    """Moves parameter adjustments through their life cycle and keeps a journal of what it did."""

    store: ParameterAdjustmentStore
    validator: ParameterAdjustmentValidator
    clock: Clock
    journal: list[str]
    engine: ParameterAdjustmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(ParameterAdjustmentStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ParameterAdjustmentStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter adjustment {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_parameter_adjustment_desk(store: ParameterAdjustmentStore, clock: Clock) -> ParameterAdjustmentDesk:
    return ParameterAdjustmentDesk(
        store=store,
        validator=default_parameter_adjustment_validator(),
        clock=clock,
        journal=[],
        engine=default_parameter_adjustment_engine(),
    )


def merge_parameter_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def parameter_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
