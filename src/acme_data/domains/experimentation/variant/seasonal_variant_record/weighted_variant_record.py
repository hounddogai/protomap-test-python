"""Weighted variant records: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedVariantRecordStatus(StrEnum):
    """Where a weighted variant record is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WeightedVariantRecord:
    """The record of a weighted variant record and its current status."""

    code: str
    title: str
    ceiling: float
    attempts: int
    capacity: int
    score: float
    version: int
    accuracy: float
    starts_at: int
    status: WeightedVariantRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedVariantRecordStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WeightedVariantRecordStatus) -> bool:
        match self.status:
            case WeightedVariantRecordStatus.DRAFT:
                return next_ == WeightedVariantRecordStatus.ACTIVE or next_ == WeightedVariantRecordStatus.CLOSED
            case WeightedVariantRecordStatus.PENDING:
                return next_ == WeightedVariantRecordStatus.CLOSED
            case WeightedVariantRecordStatus.ACTIVE:
                match next_:
                    case WeightedVariantRecordStatus.SUSPENDED | WeightedVariantRecordStatus.CLOSED:
                        return True
                return False
            case WeightedVariantRecordStatus.SUSPENDED:
                match next_:
                    case WeightedVariantRecordStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedVariantRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted variant record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_total(self) -> float:
        return round(self.accuracy + float(self.version), 2)

    def copy(self) -> WeightedVariantRecord:
        return WeightedVariantRecord(
            code=self.code,
            title=self.title,
            ceiling=self.ceiling,
            attempts=self.attempts,
            capacity=self.capacity,
            score=self.score,
            version=self.version,
            accuracy=self.accuracy,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_variant_record(code: str, title: str) -> WeightedVariantRecord:
    """Starts a weighted variant record in status draft."""
    return WeightedVariantRecord(
        code=code,
        title=title,
        ceiling=0.0,
        attempts=0,
        capacity=0,
        score=0.0,
        version=0,
        accuracy=0.0,
        starts_at=0,
        status=WeightedVariantRecordStatus.DRAFT,
    )


class WeightedVariantRecordRule(Protocol):
    """A rule a weighted variant record must pass. Check returns its problems, or none."""

    def check(self, item: WeightedVariantRecord) -> list[str]: ...


@dataclass
class WeightedVariantRecordCeilingRangeRule:
    min: float
    max: float

    def check(self, item: WeightedVariantRecord) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedVariantRecordAllowedTitleRule:
    allowed: list[str]

    def check(self, item: WeightedVariantRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is duplicated"]
        return []


@dataclass
class WeightedVariantRecordCapacityRangeRule:
    min: int
    max: int

    def check(self, item: WeightedVariantRecord) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedVariantRecordCodeLengthRule:
    max_length: int

    def check(self, item: WeightedVariantRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedVariantRecordTitleLengthRule:
    max_length: int

    def check(self, item: WeightedVariantRecord) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedVariantRecordRequiredCodeRule:
    message: str

    def check(self, item: WeightedVariantRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedVariantRecordValidator:
    """Runs every rule of a weighted variant record."""

    rules: list[WeightedVariantRecordRule]

    def validate(self, item: WeightedVariantRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedVariantRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedVariantRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_variant_record_validator() -> WeightedVariantRecordValidator:
    return WeightedVariantRecordValidator(
        rules=[WeightedVariantRecordCeilingRangeRule(min=9.1, max=3509.1), WeightedVariantRecordAllowedTitleRule(allowed=["tiered"]), WeightedVariantRecordCapacityRangeRule(min=255, max=3600), WeightedVariantRecordCodeLengthRule(max_length=32), WeightedVariantRecordTitleLengthRule(max_length=1000), WeightedVariantRecordRequiredCodeRule(message="weighted variant record needs a value")],
    )


class WeightedVariantRecordStore(Protocol):
    """Keeps weighted variant records by code."""

    def find(self, code: str) -> WeightedVariantRecord | None: ...

    def save(self, item: WeightedVariantRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedVariantRecord]: ...


@dataclass
class MemoryWeightedVariantRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedVariantRecord]
    order: list[str]

    def find(self, code: str) -> WeightedVariantRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedVariantRecord) -> None:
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

    def list(self) -> list[WeightedVariantRecord]:
        out: list[WeightedVariantRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_variant_record_store() -> WeightedVariantRecordStore:
    return MemoryWeightedVariantRecordStore(items={}, order=[])


@dataclass
class CachedWeightedVariantRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedVariantRecordStore
    entries: dict[str, WeightedVariantRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedVariantRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedVariantRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedVariantRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedVariantRecord]:
        return self.inner.list()


def new_cached_weighted_variant_record_store(
    inner: MemoryWeightedVariantRecordStore,
    ttl: int,
    clock: Clock,
) -> WeightedVariantRecordStore:
    return CachedWeightedVariantRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedVariantRecordQuery:
    """Selects weighted variant records. Empty fields match all."""

    title: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedVariantRecord) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedVariantRecord]) -> list[WeightedVariantRecord]:
        matched: list[WeightedVariantRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_variant_records(
    store: WeightedVariantRecordStore,
    query: WeightedVariantRecordQuery,
) -> list[WeightedVariantRecord]:
    return query.apply(store.list())


class WeightedVariantRecordFactor(Protocol):
    """One step of the weighted variant record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedVariantRecord, value: float) -> float: ...


@dataclass
class FlaggedWeightedVariantRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedVariantRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedVariantRecordAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: WeightedVariantRecord, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class RoundingWeightedVariantRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedVariantRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapWeightedVariantRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedVariantRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WeightedVariantRecordEngine:
    """Runs the weighted variant record steps in order and keeps a trace of each."""

    steps: list[WeightedVariantRecordFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedVariantRecord) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedVariantRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_variant_record_engine(flags: Registry) -> WeightedVariantRecordEngine:
    return WeightedVariantRecordEngine(
        steps=[FlaggedWeightedVariantRecordAdjuster(flags=flags, flag="weighted-variant-record-manual", percent=3.5), WeightedVariantRecordAccuracyOffsetAdjuster(weight=1.98), RoundingWeightedVariantRecordAdjuster(step=1.0), CapWeightedVariantRecordAdjuster(cap=46657.0)],
        trace=[],
        floor=3.1,
        ceiling=12874.8,
    )


@dataclass
class WeightedVariantRecordReport:
    """Totals of weighted variant records by title."""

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


def build_weighted_variant_record_report(
    title: str,
    items: list[WeightedVariantRecord],
    clock: Clock,
) -> WeightedVariantRecordReport:
    groups: dict[str, list[WeightedVariantRecord]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedVariantRecord] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return WeightedVariantRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedVariantRecordCoordinator:
    """Moves weighted variant records through their life cycle and keeps a journal of what it did."""

    store: WeightedVariantRecordStore
    validator: WeightedVariantRecordValidator
    clock: Clock
    journal: list[str]
    engine: WeightedVariantRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted variant record {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedVariantRecordStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted variant record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedVariantRecordStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted variant record {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_weighted_variant_record_coordinator(
    store: WeightedVariantRecordStore,
    clock: Clock,
    flags: Registry,
) -> WeightedVariantRecordCoordinator:
    return WeightedVariantRecordCoordinator(
        store=store,
        validator=default_weighted_variant_record_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_variant_record_engine(flags),
    )


def weighted_variant_record_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_weighted_variant_record_code(code: str) -> str:
    """Puts a weighted variant record code in its canonical WVR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WVR-"):
        return clean
    return f"WVR-{clean.replace(' ', '-')}"


def weighted_variant_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
