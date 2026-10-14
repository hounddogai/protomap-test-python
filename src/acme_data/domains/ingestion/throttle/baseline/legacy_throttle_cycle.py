"""Legacy throttle cycles: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyThrottleCycleStatus(StrEnum):
    """Where a legacy throttle cycle is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LegacyThrottleCycle:
    """The record of a legacy throttle cycle and its current status."""

    code: str
    name: str
    accuracy: float
    priority: int
    minimum: float
    job_id: str
    updated_at: int
    created_at: int
    row_count: int
    reviewer: str
    status: LegacyThrottleCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyThrottleCycleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LegacyThrottleCycleStatus) -> bool:
        match self.status:
            case LegacyThrottleCycleStatus.IDLE:
                match next_:
                    case LegacyThrottleCycleStatus.WARMING | LegacyThrottleCycleStatus.READY:
                        return True
                return False
            case LegacyThrottleCycleStatus.WARMING:
                return next_ == LegacyThrottleCycleStatus.READY
            case LegacyThrottleCycleStatus.READY:
                return next_ == LegacyThrottleCycleStatus.DRAINING or next_ == LegacyThrottleCycleStatus.STOPPED
            case LegacyThrottleCycleStatus.DRAINING:
                match next_:
                    case LegacyThrottleCycleStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyThrottleCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy throttle cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_value(self) -> float:
        return round(float(self.priority) - self.minimum, 2)

    def copy(self) -> LegacyThrottleCycle:
        return LegacyThrottleCycle(
            code=self.code,
            name=self.name,
            accuracy=self.accuracy,
            priority=self.priority,
            minimum=self.minimum,
            job_id=self.job_id,
            updated_at=self.updated_at,
            created_at=self.created_at,
            row_count=self.row_count,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_throttle_cycle(code: str, name: str) -> LegacyThrottleCycle:
    """Starts a legacy throttle cycle in status idle."""
    return LegacyThrottleCycle(
        code=code,
        name=name,
        accuracy=0.0,
        priority=0,
        minimum=0.0,
        job_id="",
        updated_at=0,
        created_at=0,
        row_count=0,
        reviewer="",
        status=LegacyThrottleCycleStatus.IDLE,
    )


class LegacyThrottleCycleRule(Protocol):
    """A rule a legacy throttle cycle must pass. Check returns its problems, or none."""

    def check(self, item: LegacyThrottleCycle) -> list[str]: ...


@dataclass
class LegacyThrottleCycleRequiredNameRule:
    message: str

    def check(self, item: LegacyThrottleCycle) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyThrottleCycleJobIdLengthRule:
    max_length: int

    def check(self, item: LegacyThrottleCycle) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyThrottleCycleAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: LegacyThrottleCycle) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyThrottleCycleRequiredReviewerRule:
    message: str

    def check(self, item: LegacyThrottleCycle) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyThrottleCycleNameLengthRule:
    max_length: int

    def check(self, item: LegacyThrottleCycle) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyThrottleCycleRequiredCodeRule:
    message: str

    def check(self, item: LegacyThrottleCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyThrottleCycleValidator:
    """Runs every rule of a legacy throttle cycle."""

    rules: list[LegacyThrottleCycleRule]

    def validate(self, item: LegacyThrottleCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyThrottleCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyThrottleCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_throttle_cycle_validator() -> LegacyThrottleCycleValidator:
    return LegacyThrottleCycleValidator(
        rules=[LegacyThrottleCycleRequiredNameRule(message="legacy throttle cycle needs this field"), LegacyThrottleCycleJobIdLengthRule(max_length=255), LegacyThrottleCycleAccuracyRangeRule(min=7.5, max=3835.3), LegacyThrottleCycleRequiredReviewerRule(message="legacy throttle cycle needs a value"), LegacyThrottleCycleNameLengthRule(max_length=3600), LegacyThrottleCycleRequiredCodeRule(message="legacy throttle cycle needs this field")],
    )


class LegacyThrottleCycleStore(Protocol):
    """Keeps legacy throttle cycles by code."""

    def find(self, code: str) -> LegacyThrottleCycle | None: ...

    def save(self, item: LegacyThrottleCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyThrottleCycle]: ...


@dataclass
class MemoryLegacyThrottleCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyThrottleCycle]
    order: list[str]

    def find(self, code: str) -> LegacyThrottleCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyThrottleCycle) -> None:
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

    def list(self) -> list[LegacyThrottleCycle]:
        out: list[LegacyThrottleCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_throttle_cycle_store() -> LegacyThrottleCycleStore:
    return MemoryLegacyThrottleCycleStore(items={}, order=[])


@dataclass
class CachedLegacyThrottleCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyThrottleCycleStore
    entries: dict[str, LegacyThrottleCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyThrottleCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyThrottleCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyThrottleCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyThrottleCycle]:
        return self.inner.list()


def new_cached_legacy_throttle_cycle_store(
    inner: MemoryLegacyThrottleCycleStore,
    ttl: int,
    clock: Clock,
) -> LegacyThrottleCycleStore:
    return CachedLegacyThrottleCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyThrottleCycleQuery:
    """Selects legacy throttle cycles. Empty fields match all."""

    name: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyThrottleCycle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyThrottleCycle]) -> list[LegacyThrottleCycle]:
        matched: list[LegacyThrottleCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_throttle_cycles(
    store: LegacyThrottleCycleStore,
    query: LegacyThrottleCycleQuery,
) -> list[LegacyThrottleCycle]:
    return query.apply(store.list())


class LegacyThrottleCycleModifier(Protocol):
    """One step of the legacy throttle cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyThrottleCycle, value: float) -> float: ...


@dataclass
class RoundingLegacyThrottleCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyThrottleCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapLegacyThrottleCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyThrottleCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LegacyThrottleCycleCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: LegacyThrottleCycle, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class LegacyThrottleCycleEngine:
    """Runs the legacy throttle cycle steps in order and keeps a trace of each."""

    steps: list[LegacyThrottleCycleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LegacyThrottleCycle) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[LegacyThrottleCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_legacy_throttle_cycle_engine() -> LegacyThrottleCycleEngine:
    return LegacyThrottleCycleEngine(
        steps=[RoundingLegacyThrottleCycleAdjuster(step=0.25), CapLegacyThrottleCycleAdjuster(cap=2933.0), LegacyThrottleCycleCreatedAtOffsetAdjuster(weight=0.53)],
        trace=[],
        floor=1.1,
        ceiling=86745.4,
    )


@dataclass
class LegacyThrottleCycleView:
    """How screens and exports show a legacy throttle cycle."""

    code: str
    name: str
    accuracy: str
    priority_text: str
    minimum: str
    job_id: str
    updated_at: str
    created_at: str
    row_count: str
    reviewer: str
    status_label: str


def to_legacy_throttle_cycle_view(item: LegacyThrottleCycle) -> LegacyThrottleCycleView:
    return LegacyThrottleCycleView(
        code=truncate(item.code, 40),
        name=truncate(item.name, 64),
        accuracy=format(item.accuracy, ".2f"),
        priority_text=str(item.priority),
        minimum=format(item.minimum, ".2f"),
        job_id=item.job_id,
        updated_at=str(item.updated_at),
        created_at=str(item.created_at),
        row_count=str(item.row_count),
        reviewer=truncate(item.reviewer, 120),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_throttle_cycle_views(items: list[LegacyThrottleCycle]) -> list[LegacyThrottleCycleView]:
    views: list[LegacyThrottleCycleView] = []
    for item in items:
        views.append(to_legacy_throttle_cycle_view(item))
    return views


def sum_legacy_throttle_cycle_view(view: LegacyThrottleCycleView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_priority = int(view.priority_text)
    parsed_minimum = float(view.minimum)
    return parsed_accuracy + float(parsed_priority) + parsed_minimum


@dataclass
class LegacyThrottleCycleReport:
    """Totals of legacy throttle cycles by name."""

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


def build_legacy_throttle_cycle_report(
    title: str,
    items: list[LegacyThrottleCycle],
    clock: Clock,
) -> LegacyThrottleCycleReport:
    groups: dict[str, list[LegacyThrottleCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyThrottleCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return LegacyThrottleCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_legacy_throttle_cycle_code(code: str) -> str:
    """Puts a legacy throttle cycle code in its canonical LTC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LTC-"):
        return clean
    return f"LTC-{clean.replace(' ', '-')}"


def merge_legacy_throttle_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
