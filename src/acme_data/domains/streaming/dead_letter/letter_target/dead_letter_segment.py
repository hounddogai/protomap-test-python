"""Dead letter segments: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DeadLetterSegmentStatus(StrEnum):
    """Where a dead letter segment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DeadLetterSegment:
    """A dead letter segment as the dead letter team keeps it."""

    code: str
    title: str
    capacity: int
    maximum: float
    sample_rate: float
    status: DeadLetterSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterSegmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterSegmentStatus) -> bool:
        match self.status:
            case DeadLetterSegmentStatus.IDLE:
                match next_:
                    case DeadLetterSegmentStatus.WARMING | DeadLetterSegmentStatus.DRAINING:
                        return True
                return False
            case DeadLetterSegmentStatus.WARMING:
                match next_:
                    case DeadLetterSegmentStatus.READY:
                        return True
                return False
            case DeadLetterSegmentStatus.READY:
                match next_:
                    case DeadLetterSegmentStatus.DRAINING:
                        return True
                return False
            case DeadLetterSegmentStatus.DRAINING:
                return next_ == DeadLetterSegmentStatus.STOPPED
        return False

    def move_to(self, next_: DeadLetterSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_total(self) -> float:
        return round(self.sample_rate + self.maximum, 2)

    def copy(self) -> DeadLetterSegment:
        return DeadLetterSegment(
            code=self.code,
            title=self.title,
            capacity=self.capacity,
            maximum=self.maximum,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_dead_letter_segment(code: str, title: str) -> DeadLetterSegment:
    """Starts a dead letter segment in status idle."""
    return DeadLetterSegment(
        code=code,
        title=title,
        capacity=0,
        maximum=0.0,
        sample_rate=0.0,
        status=DeadLetterSegmentStatus.IDLE,
    )


class DeadLetterSegmentRule(Protocol):
    """A rule a dead letter segment must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterSegment) -> list[str]: ...


@dataclass
class DeadLetterSegmentCodeLengthRule:
    max_length: int

    def check(self, item: DeadLetterSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterSegmentCapacityRangeRule:
    min: int
    max: int

    def check(self, item: DeadLetterSegment) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DeadLetterSegmentRequiredTitleRule:
    message: str

    def check(self, item: DeadLetterSegment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterSegmentCodePrefixRule:
    prefix: str

    def check(self, item: DeadLetterSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DeadLetterSegmentRequiredCodeRule:
    message: str

    def check(self, item: DeadLetterSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterSegmentValidator:
    """Runs every rule of a dead letter segment."""

    rules: list[DeadLetterSegmentRule]

    def validate(self, item: DeadLetterSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeadLetterSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_segment_validator() -> DeadLetterSegmentValidator:
    return DeadLetterSegmentValidator(
        rules=[DeadLetterSegmentCodeLengthRule(max_length=32), DeadLetterSegmentCapacityRangeRule(min=32, max=32), DeadLetterSegmentRequiredTitleRule(message="dead letter segment needs this field"), DeadLetterSegmentCodePrefixRule(prefix="OPS"), DeadLetterSegmentRequiredCodeRule(message="dead letter segment needs a value")],
    )


class DeadLetterSegmentStore(Protocol):
    """Keeps dead letter segments by code."""

    def find(self, code: str) -> DeadLetterSegment | None: ...

    def save(self, item: DeadLetterSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterSegment]: ...


@dataclass
class MemoryDeadLetterSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterSegment]
    order: list[str]

    def find(self, code: str) -> DeadLetterSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterSegment) -> None:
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

    def list(self) -> list[DeadLetterSegment]:
        out: list[DeadLetterSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_segment_store() -> DeadLetterSegmentStore:
    return MemoryDeadLetterSegmentStore(items={}, order=[])


@dataclass
class CachedDeadLetterSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterSegmentStore
    entries: dict[str, DeadLetterSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterSegment]:
        return self.inner.list()


def new_cached_dead_letter_segment_store(
    inner: MemoryDeadLetterSegmentStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterSegmentStore:
    return CachedDeadLetterSegmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeadLetterSegmentQuery:
    """Selects dead letter segments. Empty fields match all."""

    title: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterSegment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterSegment]) -> list[DeadLetterSegment]:
        matched: list[DeadLetterSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_segments(
    store: DeadLetterSegmentStore,
    query: DeadLetterSegmentQuery,
) -> list[DeadLetterSegment]:
    return query.apply(store.list())


class DeadLetterSegmentModifier(Protocol):
    """One step of the dead letter segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeadLetterSegment, value: float) -> float: ...


@dataclass
class DeadLetterSegmentSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: DeadLetterSegment, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class MinimumDeadLetterSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DeadLetterSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedDeadLetterSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DeadLetterSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DeadLetterSegmentEngine:
    """Runs the dead letter segment steps in order and keeps a trace of each."""

    steps: list[DeadLetterSegmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DeadLetterSegment) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DeadLetterSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_dead_letter_segment_engine(flags: Registry) -> DeadLetterSegmentEngine:
    return DeadLetterSegmentEngine(
        steps=[DeadLetterSegmentSampleRateOffsetAdjuster(weight=0.13), MinimumDeadLetterSegmentAdjuster(minimum=13.1), FlaggedDeadLetterSegmentAdjuster(flags=flags, flag="dead-letter-segment-batched", percent=-1.4)],
        trace=[],
        floor=3.0,
        ceiling=60361.9,
    )


@dataclass
class DeadLetterSegmentView:
    """How screens and exports show a dead letter segment."""

    code: str
    title_text: str
    capacity_text: str
    maximum: str
    sample_rate: str
    status_label: str


def to_dead_letter_segment_view(item: DeadLetterSegment) -> DeadLetterSegmentView:
    return DeadLetterSegmentView(
        code=item.code,
        title_text=item.title,
        capacity_text=str(item.capacity),
        maximum=format(item.maximum, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_dead_letter_segment_views(items: list[DeadLetterSegment]) -> list[DeadLetterSegmentView]:
    views: list[DeadLetterSegmentView] = []
    for item in items:
        views.append(to_dead_letter_segment_view(item))
    return views


def sum_dead_letter_segment_view(view: DeadLetterSegmentView) -> float:
    parsed_capacity = int(view.capacity_text)
    parsed_maximum = float(view.maximum)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_capacity) + parsed_maximum + parsed_sample_rate


@dataclass
class DeadLetterSegmentReport:
    """Totals of dead letter segments by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_dead_letter_segment_report(
    title: str,
    items: list[DeadLetterSegment],
    clock: Clock,
) -> DeadLetterSegmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return DeadLetterSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DeadLetterSegmentWorkflow:
    """Moves dead letter segments through their life cycle and keeps a journal of what it did."""

    store: DeadLetterSegmentStore
    validator: DeadLetterSegmentValidator
    clock: Clock
    journal: list[str]
    engine: DeadLetterSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeadLetterSegmentStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeadLetterSegmentStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter segment {code} not found")
        result = self.engine.price(item)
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


def new_dead_letter_segment_workflow(
    store: DeadLetterSegmentStore,
    clock: Clock,
    flags: Registry,
) -> DeadLetterSegmentWorkflow:
    return DeadLetterSegmentWorkflow(
        store=store,
        validator=default_dead_letter_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_dead_letter_segment_engine(flags),
    )


def dead_letter_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16173.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16173.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_dead_letter_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def dead_letter_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
