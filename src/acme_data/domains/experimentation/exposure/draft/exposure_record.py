"""Exposure records: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExposureRecordStatus(StrEnum):
    """Where a exposure record is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ExposureRecord:
    """A exposure record. Its code is unique within a tenant."""

    code: str
    label: str
    budget: float
    watermark: int
    quantity: int
    segment: str
    floor_value: float
    freshness_hours: int
    threshold: float
    category: str
    status: ExposureRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureRecordStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ExposureRecordStatus) -> bool:
        match self.status:
            case ExposureRecordStatus.NEW:
                return next_ == ExposureRecordStatus.DONE
            case ExposureRecordStatus.QUEUED:
                return next_ == ExposureRecordStatus.DONE or next_ == ExposureRecordStatus.FAILED
            case ExposureRecordStatus.RUNNING:
                match next_:
                    case ExposureRecordStatus.DONE | ExposureRecordStatus.FAILED:
                        return True
                return False
            case ExposureRecordStatus.DONE:
                match next_:
                    case ExposureRecordStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ExposureRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'exposure record'} {self.code}"

    def adjusted_value(self) -> float:
        return round(self.floor_value - self.threshold, 2)

    def copy(self) -> ExposureRecord:
        return ExposureRecord(
            code=self.code,
            label=self.label,
            budget=self.budget,
            watermark=self.watermark,
            quantity=self.quantity,
            segment=self.segment,
            floor_value=self.floor_value,
            freshness_hours=self.freshness_hours,
            threshold=self.threshold,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_exposure_record(code: str, label: str) -> ExposureRecord:
    """Starts a exposure record in status new."""
    return ExposureRecord(
        code=code,
        label=label,
        budget=0.0,
        watermark=0,
        quantity=0,
        segment="",
        floor_value=0.0,
        freshness_hours=0,
        threshold=0.0,
        category="",
        status=ExposureRecordStatus.NEW,
    )


class ExposureRecordRule(Protocol):
    """A rule a exposure record must pass. Check returns its problems, or none."""

    def check(self, item: ExposureRecord) -> list[str]: ...


@dataclass
class ExposureRecordCodeLengthRule:
    max_length: int

    def check(self, item: ExposureRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureRecordLabelLengthRule:
    max_length: int

    def check(self, item: ExposureRecord) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureRecordRequiredCodeRule:
    message: str

    def check(self, item: ExposureRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExposureRecordBudgetRangeRule:
    min: float
    max: float

    def check(self, item: ExposureRecord) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class ExposureRecordQuantityRangeRule:
    min: int
    max: int

    def check(self, item: ExposureRecord) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class ExposureRecordValidator:
    """Runs every rule of a exposure record."""

    rules: list[ExposureRecordRule]

    def validate(self, item: ExposureRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExposureRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExposureRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_exposure_record_validator() -> ExposureRecordValidator:
    return ExposureRecordValidator(
        rules=[ExposureRecordCodeLengthRule(max_length=120), ExposureRecordLabelLengthRule(max_length=1000), ExposureRecordRequiredCodeRule(message="exposure record needs this field"), ExposureRecordBudgetRangeRule(min=9.2, max=2559.4), ExposureRecordQuantityRangeRule(min=16, max=64)],
    )


class ExposureRecordStore(Protocol):
    """Keeps exposure records by code."""

    def find(self, code: str) -> ExposureRecord | None: ...

    def save(self, item: ExposureRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExposureRecord]: ...


@dataclass
class MemoryExposureRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExposureRecord]
    order: list[str]

    def find(self, code: str) -> ExposureRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExposureRecord) -> None:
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

    def list(self) -> list[ExposureRecord]:
        out: list[ExposureRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_exposure_record_store() -> ExposureRecordStore:
    return MemoryExposureRecordStore(items={}, order=[])


@dataclass
class CachedExposureRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExposureRecordStore
    entries: dict[str, ExposureRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExposureRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExposureRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExposureRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExposureRecord]:
        return self.inner.list()


def new_cached_exposure_record_store(
    inner: MemoryExposureRecordStore,
    ttl: int,
    clock: Clock,
) -> ExposureRecordStore:
    return CachedExposureRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExposureRecordQuery:
    """Selects exposure records. Empty fields match all."""

    segment: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExposureRecord) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExposureRecord]) -> list[ExposureRecord]:
        matched: list[ExposureRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_exposure_records(store: ExposureRecordStore, query: ExposureRecordQuery) -> list[ExposureRecord]:
    return query.apply(store.list())


class ExposureRecordStep(Protocol):
    """One step of the exposure record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExposureRecord, value: float) -> float: ...


@dataclass
class RoundingExposureRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExposureRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ExposureRecordFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: ExposureRecord, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class TieredExposureRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExposureRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentExposureRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExposureRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapExposureRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExposureRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SegmentExposureRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: ExposureRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ExposureRecordEngine:
    """Runs the exposure record steps in order and keeps a trace of each."""

    steps: list[ExposureRecordStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ExposureRecord) -> float:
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

    def evaluate_all(self, items: list[ExposureRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_exposure_record_engine() -> ExposureRecordEngine:
    return ExposureRecordEngine(
        steps=[RoundingExposureRecordAdjuster(step=1.0), ExposureRecordFreshnessHoursOffsetAdjuster(weight=1.53), TieredExposureRecordAdjuster(bounds=[73.0, 1035.0, 3753.0, 6795.0], rates=[1.0, 1.14, 1.06, 0.85]), PercentExposureRecordAdjuster(percent=18.2), CapExposureRecordAdjuster(cap=49510.0), SegmentExposureRecordAdjuster(factors={"west": 1.17, "north": 0.76, "east": 0.9})],
        trace=[],
        floor=3.0,
        ceiling=40490.7,
    )


@dataclass
class ExposureRecordReport:
    """Totals of exposure records by segment."""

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


def build_exposure_record_report(title: str, items: list[ExposureRecord], clock: Clock) -> ExposureRecordReport:
    groups: dict[str, list[ExposureRecord]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExposureRecord] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return ExposureRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExposureRecordWorkflow:
    """Moves exposure records through their life cycle and keeps a journal of what it did."""

    store: ExposureRecordStore
    validator: ExposureRecordValidator
    clock: Clock
    journal: list[str]
    engine: ExposureRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure record {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExposureRecordStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExposureRecordStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure record {code} not found")
        result = self.engine.run(item)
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


def new_exposure_record_workflow(store: ExposureRecordStore, clock: Clock) -> ExposureRecordWorkflow:
    return ExposureRecordWorkflow(
        store=store,
        validator=default_exposure_record_validator(),
        clock=clock,
        journal=[],
        engine=default_exposure_record_engine(),
    )


def merge_exposure_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def exposure_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def exposure_record_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_exposure_record_code(code: str) -> str:
    """Puts a exposure record code in its canonical ER- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ER-"):
        return clean
    return f"ER-{clean.replace(' ', '-')}"
