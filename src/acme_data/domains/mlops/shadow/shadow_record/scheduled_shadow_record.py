"""Scheduled shadow records: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledShadowRecordStatus(StrEnum):
    """Where a scheduled shadow record is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ScheduledShadowRecord:
    """The record of a scheduled shadow record and its current status."""

    code: str
    name: str
    capacity: int
    feature_name: str
    job_id: str
    unit: str
    pinned: bool
    budget: float
    status: ScheduledShadowRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledShadowRecordStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ScheduledShadowRecordStatus) -> bool:
        match self.status:
            case ScheduledShadowRecordStatus.IDLE:
                return next_ == ScheduledShadowRecordStatus.READY or next_ == ScheduledShadowRecordStatus.DRAINING
            case ScheduledShadowRecordStatus.WARMING:
                return next_ == ScheduledShadowRecordStatus.READY
            case ScheduledShadowRecordStatus.READY:
                match next_:
                    case ScheduledShadowRecordStatus.STOPPED:
                        return True
                return False
            case ScheduledShadowRecordStatus.DRAINING:
                return next_ == ScheduledShadowRecordStatus.STOPPED
        return False

    def move_to(self, next_: ScheduledShadowRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled shadow record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_exposure(self) -> float:
        return round(self.budget + float(self.capacity), 2)

    def copy(self) -> ScheduledShadowRecord:
        return ScheduledShadowRecord(
            code=self.code,
            name=self.name,
            capacity=self.capacity,
            feature_name=self.feature_name,
            job_id=self.job_id,
            unit=self.unit,
            pinned=self.pinned,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_scheduled_shadow_record(code: str, name: str) -> ScheduledShadowRecord:
    """Starts a scheduled shadow record in status idle."""
    return ScheduledShadowRecord(
        code=code,
        name=name,
        capacity=0,
        feature_name="",
        job_id="",
        unit="",
        pinned=False,
        budget=0.0,
        status=ScheduledShadowRecordStatus.IDLE,
    )


class ScheduledShadowRecordRule(Protocol):
    """A rule a scheduled shadow record must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledShadowRecord) -> list[str]: ...


@dataclass
class ScheduledShadowRecordBudgetRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledShadowRecord) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class ScheduledShadowRecordRequiredCodeRule:
    message: str

    def check(self, item: ScheduledShadowRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledShadowRecordNameLengthRule:
    max_length: int

    def check(self, item: ScheduledShadowRecord) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledShadowRecordValidator:
    """Runs every rule of a scheduled shadow record."""

    rules: list[ScheduledShadowRecordRule]

    def validate(self, item: ScheduledShadowRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledShadowRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledShadowRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_shadow_record_validator() -> ScheduledShadowRecordValidator:
    return ScheduledShadowRecordValidator(
        rules=[ScheduledShadowRecordBudgetRangeRule(min=0.9, max=1555.4), ScheduledShadowRecordRequiredCodeRule(message="scheduled shadow record needs a value"), ScheduledShadowRecordNameLengthRule(max_length=80)],
    )


class ScheduledShadowRecordStore(Protocol):
    """Keeps scheduled shadow records by code."""

    def find(self, code: str) -> ScheduledShadowRecord | None: ...

    def save(self, item: ScheduledShadowRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledShadowRecord]: ...


@dataclass
class MemoryScheduledShadowRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledShadowRecord]
    order: list[str]

    def find(self, code: str) -> ScheduledShadowRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledShadowRecord) -> None:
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

    def list(self) -> list[ScheduledShadowRecord]:
        out: list[ScheduledShadowRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_shadow_record_store() -> ScheduledShadowRecordStore:
    return MemoryScheduledShadowRecordStore(items={}, order=[])


@dataclass
class CachedScheduledShadowRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledShadowRecordStore
    entries: dict[str, ScheduledShadowRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledShadowRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledShadowRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledShadowRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledShadowRecord]:
        return self.inner.list()


def new_cached_scheduled_shadow_record_store(
    inner: MemoryScheduledShadowRecordStore,
    ttl: int,
    clock: Clock,
) -> ScheduledShadowRecordStore:
    return CachedScheduledShadowRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledShadowRecordQuery:
    """Selects scheduled shadow records. Empty fields match all."""

    unit: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledShadowRecord) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledShadowRecord]) -> list[ScheduledShadowRecord]:
        matched: list[ScheduledShadowRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_shadow_records(
    store: ScheduledShadowRecordStore,
    query: ScheduledShadowRecordQuery,
) -> list[ScheduledShadowRecord]:
    return query.apply(store.list())


class ScheduledShadowRecordModifier(Protocol):
    """One step of the scheduled shadow record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledShadowRecord, value: float) -> float: ...


@dataclass
class PercentScheduledShadowRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledShadowRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredScheduledShadowRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledShadowRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumScheduledShadowRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledShadowRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class UnitScheduledShadowRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: ScheduledShadowRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ScheduledShadowRecordEngine:
    """Runs the scheduled shadow record steps in order and keeps a trace of each."""

    steps: list[ScheduledShadowRecordModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduledShadowRecord) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledShadowRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_scheduled_shadow_record_engine() -> ScheduledShadowRecordEngine:
    return ScheduledShadowRecordEngine(
        steps=[PercentScheduledShadowRecordAdjuster(percent=9.2), TieredScheduledShadowRecordAdjuster(bounds=[5379.0, 5439.0, 9288.0, 9541.0], rates=[1.16, 1.16, 0.82, 0.95]), MinimumScheduledShadowRecordAdjuster(minimum=43.7), UnitScheduledShadowRecordAdjuster(factors={"east": 0.89, "south": 1.13, "west": 1.39})],
        trace=[],
        floor=0.0,
        ceiling=16802.6,
    )


@dataclass
class ScheduledShadowRecordView:
    """How screens and exports show a scheduled shadow record."""

    code_text: str
    name_text: str
    capacity: str
    feature_name: str
    job_id: str
    unit: str
    pinned: str
    budget: str
    status_label: str


def to_scheduled_shadow_record_view(item: ScheduledShadowRecord) -> ScheduledShadowRecordView:
    return ScheduledShadowRecordView(
        code_text=item.code,
        name_text=item.name,
        capacity=str(item.capacity),
        feature_name=truncate(item.feature_name, 120),
        job_id=item.job_id,
        unit=truncate(item.unit, 80),
        pinned=f"{item.pinned}",
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_shadow_record_views(items: list[ScheduledShadowRecord]) -> list[ScheduledShadowRecordView]:
    views: list[ScheduledShadowRecordView] = []
    for item in items:
        views.append(to_scheduled_shadow_record_view(item))
    return views


def sum_scheduled_shadow_record_view(view: ScheduledShadowRecordView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_budget = float(view.budget)
    return float(parsed_capacity) + parsed_budget


@dataclass
class ScheduledShadowRecordReport:
    """Totals of scheduled shadow records by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_scheduled_shadow_record_report(
    title: str,
    items: list[ScheduledShadowRecord],
    clock: Clock,
) -> ScheduledShadowRecordReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledShadowRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledShadowRecordService:
    """Moves scheduled shadow records through their life cycle and keeps a journal of what it did."""

    store: ScheduledShadowRecordStore
    validator: ScheduledShadowRecordValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledShadowRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled shadow record {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledShadowRecordStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled shadow record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledShadowRecordStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled shadow record {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_scheduled_shadow_record_service(
    store: ScheduledShadowRecordStore,
    clock: Clock,
) -> ScheduledShadowRecordService:
    return ScheduledShadowRecordService(
        store=store,
        validator=default_scheduled_shadow_record_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_shadow_record_engine(),
    )


def scheduled_shadow_record_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def scheduled_shadow_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def probe_scheduled_shadow_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-shadow-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
