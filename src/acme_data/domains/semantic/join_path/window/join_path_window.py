"""Join path windows: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class JoinPathWindowStatus(StrEnum):
    """Where a join path window is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class JoinPathWindow:
    """A join path window. Its code is unique within a tenant."""

    code: str
    name: str
    priority: int
    score: float
    source: str
    threshold: float
    region: str
    sequence: int
    batch_size: int
    grace_days: int
    partition: str
    status: JoinPathWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathWindowStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: JoinPathWindowStatus) -> bool:
        match self.status:
            case JoinPathWindowStatus.DRAFT:
                return next_ == JoinPathWindowStatus.PENDING or next_ == JoinPathWindowStatus.ACTIVE
            case JoinPathWindowStatus.PENDING:
                match next_:
                    case JoinPathWindowStatus.ACTIVE | JoinPathWindowStatus.CLOSED:
                        return True
                return False
            case JoinPathWindowStatus.ACTIVE:
                return next_ == JoinPathWindowStatus.SUSPENDED
            case JoinPathWindowStatus.SUSPENDED:
                return next_ == JoinPathWindowStatus.CLOSED
        return False

    def move_to(self, next_: JoinPathWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'join path window'} {self.code}"

    def effective_volume(self) -> float:
        return round(self.score * float(self.sequence), 2)

    def copy(self) -> JoinPathWindow:
        return JoinPathWindow(
            code=self.code,
            name=self.name,
            priority=self.priority,
            score=self.score,
            source=self.source,
            threshold=self.threshold,
            region=self.region,
            sequence=self.sequence,
            batch_size=self.batch_size,
            grace_days=self.grace_days,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_join_path_window(code: str, name: str) -> JoinPathWindow:
    """Starts a join path window in status draft."""
    return JoinPathWindow(
        code=code,
        name=name,
        priority=0,
        score=0.0,
        source="",
        threshold=0.0,
        region="",
        sequence=0,
        batch_size=0,
        grace_days=0,
        partition="",
        status=JoinPathWindowStatus.DRAFT,
    )


class JoinPathWindowRule(Protocol):
    """A rule a join path window must pass. Check returns its problems, or none."""

    def check(self, item: JoinPathWindow) -> list[str]: ...


@dataclass
class JoinPathWindowNameLengthRule:
    max_length: int

    def check(self, item: JoinPathWindow) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathWindowPriorityRangeRule:
    min: int
    max: int

    def check(self, item: JoinPathWindow) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class JoinPathWindowRequiredCodeRule:
    message: str

    def check(self, item: JoinPathWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathWindowRequiredSourceRule:
    message: str

    def check(self, item: JoinPathWindow) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathWindowRequiredNameRule:
    message: str

    def check(self, item: JoinPathWindow) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathWindowThresholdRangeRule:
    min: float
    max: float

    def check(self, item: JoinPathWindow) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class JoinPathWindowValidator:
    """Runs every rule of a join path window."""

    rules: list[JoinPathWindowRule]

    def validate(self, item: JoinPathWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: JoinPathWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[JoinPathWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_join_path_window_validator() -> JoinPathWindowValidator:
    return JoinPathWindowValidator(
        rules=[JoinPathWindowNameLengthRule(max_length=80), JoinPathWindowPriorityRangeRule(min=120, max=3600), JoinPathWindowRequiredCodeRule(message="join path window needs an entry"), JoinPathWindowRequiredSourceRule(message="join path window needs a value"), JoinPathWindowRequiredNameRule(message="join path window needs a value"), JoinPathWindowThresholdRangeRule(min=5.6, max=2852.0)],
    )


class JoinPathWindowStore(Protocol):
    """Keeps join path windows by code."""

    def find(self, code: str) -> JoinPathWindow | None: ...

    def save(self, item: JoinPathWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathWindow]: ...


@dataclass
class MemoryJoinPathWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathWindow]
    order: list[str]

    def find(self, code: str) -> JoinPathWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathWindow) -> None:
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

    def list(self) -> list[JoinPathWindow]:
        out: list[JoinPathWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_window_store() -> JoinPathWindowStore:
    return MemoryJoinPathWindowStore(items={}, order=[])


@dataclass
class CachedJoinPathWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathWindowStore
    entries: dict[str, JoinPathWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathWindow]:
        return self.inner.list()


def new_cached_join_path_window_store(
    inner: MemoryJoinPathWindowStore,
    ttl: int,
    clock: Clock,
) -> JoinPathWindowStore:
    return CachedJoinPathWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class JoinPathWindowQuery:
    """Selects join path windows. Empty fields match all."""

    source: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathWindow) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathWindow]) -> list[JoinPathWindow]:
        matched: list[JoinPathWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_windows(store: JoinPathWindowStore, query: JoinPathWindowQuery) -> list[JoinPathWindow]:
    return query.apply(store.list())


class JoinPathWindowFactor(Protocol):
    """One step of the join path window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: JoinPathWindow, value: float) -> float: ...


@dataclass
class CapJoinPathWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: JoinPathWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class JoinPathWindowSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: JoinPathWindow, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class MinimumJoinPathWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: JoinPathWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredJoinPathWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: JoinPathWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class JoinPathWindowEngine:
    """Runs the join path window steps in order and keeps a trace of each."""

    steps: list[JoinPathWindowFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: JoinPathWindow) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[JoinPathWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_join_path_window_engine() -> JoinPathWindowEngine:
    return JoinPathWindowEngine(
        steps=[CapJoinPathWindowAdjuster(cap=4987.0), JoinPathWindowSequenceOffsetAdjuster(weight=1.9), MinimumJoinPathWindowAdjuster(minimum=15.9), TieredJoinPathWindowAdjuster(bounds=[1451.0, 1873.0, 2835.0], rates=[0.97, 1.01, 1.0])],
        trace=[],
        floor=0.9,
        ceiling=54876.9,
    )


@dataclass
class JoinPathWindowReport:
    """Totals of join path windows by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_join_path_window_report(title: str, items: list[JoinPathWindow], clock: Clock) -> JoinPathWindowReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return JoinPathWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class JoinPathWindowWorkflow:
    """Moves join path windows through their life cycle and keeps a journal of what it did."""

    store: JoinPathWindowStore
    validator: JoinPathWindowValidator
    clock: Clock
    journal: list[str]
    engine: JoinPathWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path window {code} not found")
        self.validator.require_valid(item)
        item.move_to(JoinPathWindowStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(JoinPathWindowStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path window {code} not found")
        result = self.engine.compute(item)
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


def new_join_path_window_workflow(store: JoinPathWindowStore, clock: Clock) -> JoinPathWindowWorkflow:
    return JoinPathWindowWorkflow(
        store=store,
        validator=default_join_path_window_validator(),
        clock=clock,
        journal=[],
        engine=default_join_path_window_engine(),
    )


def merge_join_path_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_join_path_window_code(code: str) -> str:
    """Puts a join path window code in its canonical JPW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("JPW-"):
        return clean
    return f"JPW-{clean.replace(' ', '-')}"
