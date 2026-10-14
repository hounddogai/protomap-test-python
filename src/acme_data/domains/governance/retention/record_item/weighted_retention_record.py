"""Weighted retention records: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedRetentionRecordStatus(StrEnum):
    """Where a weighted retention record is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WeightedRetentionRecord:
    """A weighted retention record as the retention team keeps it."""

    code: str
    label: str
    cost: float
    margin: float
    locale: str
    expires_at: int
    notes: str
    retries: int
    region: str
    status: WeightedRetentionRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedRetentionRecordStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WeightedRetentionRecordStatus) -> bool:
        match self.status:
            case WeightedRetentionRecordStatus.DRAFT:
                match next_:
                    case WeightedRetentionRecordStatus.PENDING:
                        return True
                return False
            case WeightedRetentionRecordStatus.PENDING:
                match next_:
                    case WeightedRetentionRecordStatus.CLOSED:
                        return True
                return False
            case WeightedRetentionRecordStatus.ACTIVE:
                match next_:
                    case WeightedRetentionRecordStatus.SUSPENDED | WeightedRetentionRecordStatus.CLOSED:
                        return True
                return False
            case WeightedRetentionRecordStatus.SUSPENDED:
                return next_ == WeightedRetentionRecordStatus.CLOSED
        return False

    def move_to(self, next_: WeightedRetentionRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted retention record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'weighted retention record'} {self.code}"

    def net_load(self) -> float:
        return round(self.cost - float(self.expires_at), 2)

    def copy(self) -> WeightedRetentionRecord:
        return WeightedRetentionRecord(
            code=self.code,
            label=self.label,
            cost=self.cost,
            margin=self.margin,
            locale=self.locale,
            expires_at=self.expires_at,
            notes=self.notes,
            retries=self.retries,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_weighted_retention_record(code: str, label: str) -> WeightedRetentionRecord:
    """Starts a weighted retention record in status draft."""
    return WeightedRetentionRecord(
        code=code,
        label=label,
        cost=0.0,
        margin=0.0,
        locale="",
        expires_at=0,
        notes="",
        retries=0,
        region="",
        status=WeightedRetentionRecordStatus.DRAFT,
    )


class WeightedRetentionRecordRule(Protocol):
    """A rule a weighted retention record must pass. Check returns its problems, or none."""

    def check(self, item: WeightedRetentionRecord) -> list[str]: ...


@dataclass
class WeightedRetentionRecordRequiredLabelRule:
    message: str

    def check(self, item: WeightedRetentionRecord) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedRetentionRecordRequiredCodeRule:
    message: str

    def check(self, item: WeightedRetentionRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedRetentionRecordExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: WeightedRetentionRecord) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedRetentionRecordLocaleLengthRule:
    max_length: int

    def check(self, item: WeightedRetentionRecord) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedRetentionRecordValidator:
    """Runs every rule of a weighted retention record."""

    rules: list[WeightedRetentionRecordRule]

    def validate(self, item: WeightedRetentionRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedRetentionRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedRetentionRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_retention_record_validator() -> WeightedRetentionRecordValidator:
    return WeightedRetentionRecordValidator(
        rules=[WeightedRetentionRecordRequiredLabelRule(message="weighted retention record needs this field"), WeightedRetentionRecordRequiredCodeRule(message="weighted retention record needs a value"), WeightedRetentionRecordExpiresAtRangeRule(min=120, max=255), WeightedRetentionRecordLocaleLengthRule(max_length=1000)],
    )


class WeightedRetentionRecordStore(Protocol):
    """Keeps weighted retention records by code."""

    def find(self, code: str) -> WeightedRetentionRecord | None: ...

    def save(self, item: WeightedRetentionRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedRetentionRecord]: ...


@dataclass
class MemoryWeightedRetentionRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedRetentionRecord]
    order: list[str]

    def find(self, code: str) -> WeightedRetentionRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedRetentionRecord) -> None:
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

    def list(self) -> list[WeightedRetentionRecord]:
        out: list[WeightedRetentionRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_retention_record_store() -> WeightedRetentionRecordStore:
    return MemoryWeightedRetentionRecordStore(items={}, order=[])


@dataclass
class CachedWeightedRetentionRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedRetentionRecordStore
    entries: dict[str, WeightedRetentionRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedRetentionRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedRetentionRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedRetentionRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedRetentionRecord]:
        return self.inner.list()


def new_cached_weighted_retention_record_store(
    inner: MemoryWeightedRetentionRecordStore,
    ttl: int,
    clock: Clock,
) -> WeightedRetentionRecordStore:
    return CachedWeightedRetentionRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedRetentionRecordQuery:
    """Selects weighted retention records. Empty fields match all."""

    locale: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedRetentionRecord) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedRetentionRecord]) -> list[WeightedRetentionRecord]:
        matched: list[WeightedRetentionRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_retention_records(
    store: WeightedRetentionRecordStore,
    query: WeightedRetentionRecordQuery,
) -> list[WeightedRetentionRecord]:
    return query.apply(store.list())


class WeightedRetentionRecordAdjuster(Protocol):
    """One step of the weighted retention record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedRetentionRecord, value: float) -> float: ...


@dataclass
class RoundingWeightedRetentionRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedRetentionRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapWeightedRetentionRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedRetentionRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumWeightedRetentionRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedRetentionRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedWeightedRetentionRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedRetentionRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedRetentionRecordExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: WeightedRetentionRecord, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class WeightedRetentionRecordEngine:
    """Runs the weighted retention record steps in order and keeps a trace of each."""

    steps: list[WeightedRetentionRecordAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedRetentionRecord) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedRetentionRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_retention_record_engine(flags: Registry) -> WeightedRetentionRecordEngine:
    return WeightedRetentionRecordEngine(
        steps=[RoundingWeightedRetentionRecordAdjuster(step=1.0), CapWeightedRetentionRecordAdjuster(cap=26592.0), MinimumWeightedRetentionRecordAdjuster(minimum=29.0), FlaggedWeightedRetentionRecordAdjuster(flags=flags, flag="weighted-retention-record-tiered", percent=-5.5), WeightedRetentionRecordExpiresAtOffsetAdjuster(weight=0.27)],
        trace=[],
        floor=1.0,
        ceiling=85668.0,
    )


@dataclass
class WeightedRetentionRecordReport:
    """Totals of weighted retention records by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_weighted_retention_record_report(
    title: str,
    items: list[WeightedRetentionRecord],
    clock: Clock,
) -> WeightedRetentionRecordReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return WeightedRetentionRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedRetentionRecordManager:
    """Moves weighted retention records through their life cycle and keeps a journal of what it did."""

    store: WeightedRetentionRecordStore
    validator: WeightedRetentionRecordValidator
    clock: Clock
    journal: list[str]
    engine: WeightedRetentionRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted retention record {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedRetentionRecordStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted retention record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedRetentionRecordStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted retention record {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_weighted_retention_record_manager(
    store: WeightedRetentionRecordStore,
    clock: Clock,
    flags: Registry,
) -> WeightedRetentionRecordManager:
    return WeightedRetentionRecordManager(
        store=store,
        validator=default_weighted_retention_record_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_retention_record_engine(flags),
    )


def weighted_retention_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def weighted_retention_record_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_weighted_retention_record(score: float) -> str:
    """Names the band a weighted retention record score falls in."""
    if score < 21.7:
        return "high"
    if score < 36.3:
        return "minimal"
    if score < 84.5:
        return "ok"
    if score < 91.1:
        return "watch"
    return "elevated"


def merge_weighted_retention_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
