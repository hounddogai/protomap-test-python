"""Seasonal dimension records: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalDimensionRecordStatus(StrEnum):
    """Where a seasonal dimension record is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class SeasonalDimensionRecord:
    """A seasonal dimension record. Its code is unique within a tenant."""

    code: str
    title: str
    expires_at: int
    sequence: int
    name: str
    schema_version: int
    segment: str
    pinned: bool
    archived: bool
    rate: float
    status: SeasonalDimensionRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalDimensionRecordStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: SeasonalDimensionRecordStatus) -> bool:
        match self.status:
            case SeasonalDimensionRecordStatus.PLANNED:
                return next_ == SeasonalDimensionRecordStatus.IN_PROGRESS or next_ == SeasonalDimensionRecordStatus.CANCELLED
            case SeasonalDimensionRecordStatus.SCHEDULED:
                return next_ == SeasonalDimensionRecordStatus.IN_PROGRESS
            case SeasonalDimensionRecordStatus.IN_PROGRESS:
                return next_ == SeasonalDimensionRecordStatus.COMPLETED
            case SeasonalDimensionRecordStatus.COMPLETED:
                return next_ == SeasonalDimensionRecordStatus.CANCELLED
        return False

    def move_to(self, next_: SeasonalDimensionRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal dimension record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_value(self) -> float:
        return round(float(self.sequence) + float(self.schema_version), 2)

    def copy(self) -> SeasonalDimensionRecord:
        return SeasonalDimensionRecord(
            code=self.code,
            title=self.title,
            expires_at=self.expires_at,
            sequence=self.sequence,
            name=self.name,
            schema_version=self.schema_version,
            segment=self.segment,
            pinned=self.pinned,
            archived=self.archived,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_seasonal_dimension_record(code: str, title: str) -> SeasonalDimensionRecord:
    """Starts a seasonal dimension record in status planned."""
    return SeasonalDimensionRecord(
        code=code,
        title=title,
        expires_at=0,
        sequence=0,
        name="",
        schema_version=0,
        segment="",
        pinned=False,
        archived=False,
        rate=0.0,
        status=SeasonalDimensionRecordStatus.PLANNED,
    )


class SeasonalDimensionRecordRule(Protocol):
    """A rule a seasonal dimension record must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalDimensionRecord) -> list[str]: ...


@dataclass
class SeasonalDimensionRecordRequiredCodeRule:
    message: str

    def check(self, item: SeasonalDimensionRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalDimensionRecordSegmentLengthRule:
    max_length: int

    def check(self, item: SeasonalDimensionRecord) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalDimensionRecordTitleLengthRule:
    max_length: int

    def check(self, item: SeasonalDimensionRecord) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalDimensionRecordExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalDimensionRecord) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class SeasonalDimensionRecordRateRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalDimensionRecord) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class SeasonalDimensionRecordSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalDimensionRecord) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class SeasonalDimensionRecordValidator:
    """Runs every rule of a seasonal dimension record."""

    rules: list[SeasonalDimensionRecordRule]

    def validate(self, item: SeasonalDimensionRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalDimensionRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalDimensionRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_dimension_record_validator() -> SeasonalDimensionRecordValidator:
    return SeasonalDimensionRecordValidator(
        rules=[SeasonalDimensionRecordRequiredCodeRule(message="seasonal dimension record needs a value"), SeasonalDimensionRecordSegmentLengthRule(max_length=86400), SeasonalDimensionRecordTitleLengthRule(max_length=86400), SeasonalDimensionRecordExpiresAtRangeRule(min=120, max=255), SeasonalDimensionRecordRateRangeRule(min=5.6, max=2306.3), SeasonalDimensionRecordSchemaVersionRangeRule(min=1000, max=3600)],
    )


class SeasonalDimensionRecordStore(Protocol):
    """Keeps seasonal dimension records by code."""

    def find(self, code: str) -> SeasonalDimensionRecord | None: ...

    def save(self, item: SeasonalDimensionRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalDimensionRecord]: ...


@dataclass
class MemorySeasonalDimensionRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalDimensionRecord]
    order: list[str]

    def find(self, code: str) -> SeasonalDimensionRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalDimensionRecord) -> None:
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

    def list(self) -> list[SeasonalDimensionRecord]:
        out: list[SeasonalDimensionRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_dimension_record_store() -> SeasonalDimensionRecordStore:
    return MemorySeasonalDimensionRecordStore(items={}, order=[])


@dataclass
class CachedSeasonalDimensionRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalDimensionRecordStore
    entries: dict[str, SeasonalDimensionRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalDimensionRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalDimensionRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalDimensionRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalDimensionRecord]:
        return self.inner.list()


def new_cached_seasonal_dimension_record_store(
    inner: MemorySeasonalDimensionRecordStore,
    ttl: int,
    clock: Clock,
) -> SeasonalDimensionRecordStore:
    return CachedSeasonalDimensionRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalDimensionRecordQuery:
    """Selects seasonal dimension records. Empty fields match all."""

    segment: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalDimensionRecord) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalDimensionRecord]) -> list[SeasonalDimensionRecord]:
        matched: list[SeasonalDimensionRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_dimension_records(
    store: SeasonalDimensionRecordStore,
    query: SeasonalDimensionRecordQuery,
) -> list[SeasonalDimensionRecord]:
    return query.apply(store.list())


class SeasonalDimensionRecordAdjuster(Protocol):
    """One step of the seasonal dimension record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalDimensionRecord, value: float) -> float: ...


@dataclass
class RoundingSeasonalDimensionRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalDimensionRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SegmentSeasonalDimensionRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: SeasonalDimensionRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SeasonalDimensionRecordRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: SeasonalDimensionRecord, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class MinimumSeasonalDimensionRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalDimensionRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentSeasonalDimensionRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalDimensionRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapSeasonalDimensionRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalDimensionRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SeasonalDimensionRecordEngine:
    """Runs the seasonal dimension record steps in order and keeps a trace of each."""

    steps: list[SeasonalDimensionRecordAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalDimensionRecord) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalDimensionRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_dimension_record_engine() -> SeasonalDimensionRecordEngine:
    return SeasonalDimensionRecordEngine(
        steps=[RoundingSeasonalDimensionRecordAdjuster(step=0.1), SegmentSeasonalDimensionRecordAdjuster(factors={"east": 1.16}), SeasonalDimensionRecordRateOffsetAdjuster(weight=0.35), MinimumSeasonalDimensionRecordAdjuster(minimum=40.7), PercentSeasonalDimensionRecordAdjuster(percent=-21.0), CapSeasonalDimensionRecordAdjuster(cap=49946.0)],
        trace=[],
        floor=0.2,
        ceiling=95976.2,
    )


@dataclass
class SeasonalDimensionRecordView:
    """How screens and exports show a seasonal dimension record."""

    code: str
    title_text: str
    expires_at: str
    sequence: str
    name_text: str
    schema_version: str
    segment: str
    pinned: str
    archived_text: str
    rate_text: str
    status_label: str


def to_seasonal_dimension_record_view(item: SeasonalDimensionRecord) -> SeasonalDimensionRecordView:
    return SeasonalDimensionRecordView(
        code=item.code,
        title_text=truncate(item.title, 120),
        expires_at=str(item.expires_at),
        sequence=str(item.sequence),
        name_text=item.name,
        schema_version=str(item.schema_version),
        segment=item.segment,
        pinned=f"{item.pinned}",
        archived_text=f"{item.archived}",
        rate_text=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_dimension_record_views(items: list[SeasonalDimensionRecord]) -> list[SeasonalDimensionRecordView]:
    views: list[SeasonalDimensionRecordView] = []
    for item in items:
        views.append(to_seasonal_dimension_record_view(item))
    return views


def sum_seasonal_dimension_record_view(view: SeasonalDimensionRecordView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_sequence = int(view.sequence)
    parsed_schema_version = int(view.schema_version)
    return float(parsed_expires_at) + float(parsed_sequence) + float(parsed_schema_version)


@dataclass
class SeasonalDimensionRecordReport:
    """Totals of seasonal dimension records by segment."""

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


def build_seasonal_dimension_record_report(
    title: str,
    items: list[SeasonalDimensionRecord],
    clock: Clock,
) -> SeasonalDimensionRecordReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalDimensionRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalDimensionRecordDesk:
    """Moves seasonal dimension records through their life cycle and keeps a journal of what it did."""

    store: SeasonalDimensionRecordStore
    validator: SeasonalDimensionRecordValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalDimensionRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal dimension record {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalDimensionRecordStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal dimension record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalDimensionRecordStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal dimension record {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_seasonal_dimension_record_desk(
    store: SeasonalDimensionRecordStore,
    clock: Clock,
) -> SeasonalDimensionRecordDesk:
    return SeasonalDimensionRecordDesk(
        store=store,
        validator=default_seasonal_dimension_record_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_dimension_record_engine(),
    )


def seasonal_dimension_record_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def seasonal_dimension_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.37
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
