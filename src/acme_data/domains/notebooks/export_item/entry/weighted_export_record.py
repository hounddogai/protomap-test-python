"""Weighted export records: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class WeightedExportRecordStatus(StrEnum):
    """Where a weighted export record is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WeightedExportRecord:
    """A weighted export record. Its code is unique within a tenant."""

    code: str
    label: str
    batch_size: int
    discount: float
    version: int
    attempts: int
    status: WeightedExportRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedExportRecordStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WeightedExportRecordStatus) -> bool:
        match self.status:
            case WeightedExportRecordStatus.PLANNED:
                match next_:
                    case WeightedExportRecordStatus.IN_PROGRESS:
                        return True
                return False
            case WeightedExportRecordStatus.SCHEDULED:
                return next_ == WeightedExportRecordStatus.CANCELLED
            case WeightedExportRecordStatus.IN_PROGRESS:
                return next_ == WeightedExportRecordStatus.COMPLETED
            case WeightedExportRecordStatus.COMPLETED:
                return next_ == WeightedExportRecordStatus.CANCELLED
        return False

    def move_to(self, next_: WeightedExportRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted export record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{'weighted export record'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.version) * float(self.batch_size), 2)

    def copy(self) -> WeightedExportRecord:
        return WeightedExportRecord(
            code=self.code,
            label=self.label,
            batch_size=self.batch_size,
            discount=self.discount,
            version=self.version,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_export_record(code: str, label: str) -> WeightedExportRecord:
    """Starts a weighted export record in status planned."""
    return WeightedExportRecord(
        code=code,
        label=label,
        batch_size=0,
        discount=0.0,
        version=0,
        attempts=0,
        status=WeightedExportRecordStatus.PLANNED,
    )


class WeightedExportRecordRule(Protocol):
    """A rule a weighted export record must pass. Check returns its problems, or none."""

    def check(self, item: WeightedExportRecord) -> list[str]: ...


@dataclass
class WeightedExportRecordVersionRangeRule:
    min: int
    max: int

    def check(self, item: WeightedExportRecord) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class WeightedExportRecordDiscountRangeRule:
    min: float
    max: float

    def check(self, item: WeightedExportRecord) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class WeightedExportRecordBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: WeightedExportRecord) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedExportRecordValidator:
    """Runs every rule of a weighted export record."""

    rules: list[WeightedExportRecordRule]

    def validate(self, item: WeightedExportRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedExportRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedExportRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_export_record_validator() -> WeightedExportRecordValidator:
    return WeightedExportRecordValidator(
        rules=[WeightedExportRecordVersionRangeRule(min=16, max=1000), WeightedExportRecordDiscountRangeRule(min=4.6, max=4967.7), WeightedExportRecordBatchSizeRangeRule(min=32, max=120)],
    )


class WeightedExportRecordStore(Protocol):
    """Keeps weighted export records by code."""

    def find(self, code: str) -> WeightedExportRecord | None: ...

    def save(self, item: WeightedExportRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedExportRecord]: ...


@dataclass
class MemoryWeightedExportRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedExportRecord]
    order: list[str]

    def find(self, code: str) -> WeightedExportRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedExportRecord) -> None:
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

    def list(self) -> list[WeightedExportRecord]:
        out: list[WeightedExportRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_export_record_store() -> WeightedExportRecordStore:
    return MemoryWeightedExportRecordStore(items={}, order=[])


@dataclass
class CachedWeightedExportRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedExportRecordStore
    entries: dict[str, WeightedExportRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedExportRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedExportRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedExportRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedExportRecord]:
        return self.inner.list()


def new_cached_weighted_export_record_store(
    inner: MemoryWeightedExportRecordStore,
    ttl: int,
    clock: Clock,
) -> WeightedExportRecordStore:
    return CachedWeightedExportRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedExportRecordQuery:
    """Selects weighted export records. Empty fields match all."""

    label: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedExportRecord) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedExportRecord]) -> list[WeightedExportRecord]:
        matched: list[WeightedExportRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_export_records(
    store: WeightedExportRecordStore,
    query: WeightedExportRecordQuery,
) -> list[WeightedExportRecord]:
    return query.apply(store.list())


class WeightedExportRecordStep(Protocol):
    """One step of the weighted export record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedExportRecord, value: float) -> float: ...


@dataclass
class LabelWeightedExportRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: WeightedExportRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingWeightedExportRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedExportRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedWeightedExportRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedExportRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentWeightedExportRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedExportRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapWeightedExportRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedExportRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumWeightedExportRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedExportRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class WeightedExportRecordEngine:
    """Runs the weighted export record steps in order and keeps a trace of each."""

    steps: list[WeightedExportRecordStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedExportRecord) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedExportRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_export_record_engine(flags: Registry) -> WeightedExportRecordEngine:
    return WeightedExportRecordEngine(
        steps=[LabelWeightedExportRecordAdjuster(factors={"west": 1.08}), RoundingWeightedExportRecordAdjuster(step=0.05), FlaggedWeightedExportRecordAdjuster(flags=flags, flag="weighted-export-record-fallback", percent=6.0), PercentWeightedExportRecordAdjuster(percent=5.7), CapWeightedExportRecordAdjuster(cap=30847.0), MinimumWeightedExportRecordAdjuster(minimum=4.5)],
        trace=[],
        floor=0.8,
        ceiling=90809.8,
    )


@dataclass
class WeightedExportRecordView:
    """How screens and exports show a weighted export record."""

    code: str
    label: str
    batch_size: str
    discount: str
    version: str
    attempts: str
    status_label: str


def to_weighted_export_record_view(item: WeightedExportRecord) -> WeightedExportRecordView:
    return WeightedExportRecordView(
        code=truncate(item.code, 40),
        label=item.label,
        batch_size=str(item.batch_size),
        discount=format(item.discount, ".2f"),
        version=str(item.version),
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_export_record_views(items: list[WeightedExportRecord]) -> list[WeightedExportRecordView]:
    views: list[WeightedExportRecordView] = []
    for item in items:
        views.append(to_weighted_export_record_view(item))
    return views


def sum_weighted_export_record_view(view: WeightedExportRecordView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_discount = float(view.discount)
    parsed_version = int(view.version)
    return float(parsed_batch_size) + parsed_discount + float(parsed_version)


@dataclass
class WeightedExportRecordDesk:
    """Moves weighted export records through their life cycle and keeps a journal of what it did."""

    store: WeightedExportRecordStore
    validator: WeightedExportRecordValidator
    clock: Clock
    journal: list[str]
    engine: WeightedExportRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted export record {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedExportRecordStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted export record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedExportRecordStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted export record {code} not found")
        result = self.engine.evaluate(item)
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


def new_weighted_export_record_desk(
    store: WeightedExportRecordStore,
    clock: Clock,
    flags: Registry,
) -> WeightedExportRecordDesk:
    return WeightedExportRecordDesk(
        store=store,
        validator=default_weighted_export_record_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_export_record_engine(flags),
    )


def classify_weighted_export_record(score: float) -> str:
    """Names the band a weighted export record score falls in."""
    if score < 29.4:
        return "watch"
    if score < 32.5:
        return "ok"
    if score < 43.4:
        return "minimal"
    if score < 48.2:
        return "medium"
    return "high"


def probe_weighted_export_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-export-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
