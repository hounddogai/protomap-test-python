"""Pending dimension records: the record, its validation rules, stores, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.segment.tiered_measure_slot import (
    TieredMeasureSlot,
    classify_tiered_measure_slot,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class PendingDimensionRecordStatus(StrEnum):
    """Where a pending dimension record is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PendingDimensionRecord:
    """One pending dimension record, with what the planners need to act on it."""

    code: str
    name: str
    minimum: float
    active: bool
    updated_at: int
    status: PendingDimensionRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingDimensionRecordStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PendingDimensionRecordStatus) -> bool:
        match self.status:
            case PendingDimensionRecordStatus.REQUESTED:
                return next_ == PendingDimensionRecordStatus.GRANTED
            case PendingDimensionRecordStatus.GRANTED:
                return next_ == PendingDimensionRecordStatus.REVOKED or next_ == PendingDimensionRecordStatus.EXPIRED
            case PendingDimensionRecordStatus.REVOKED:
                return next_ == PendingDimensionRecordStatus.EXPIRED
        return False

    def move_to(self, next_: PendingDimensionRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending dimension record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_exposure(self) -> float:
        return round(float(self.updated_at) + self.minimum, 2)

    def copy(self) -> PendingDimensionRecord:
        return PendingDimensionRecord(
            code=self.code,
            name=self.name,
            minimum=self.minimum,
            active=self.active,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_dimension_record(code: str, name: str) -> PendingDimensionRecord:
    """Starts a pending dimension record in status requested."""
    return PendingDimensionRecord(
        code=code,
        name=name,
        minimum=0.0,
        active=False,
        updated_at=0,
        status=PendingDimensionRecordStatus.REQUESTED,
    )


class PendingDimensionRecordRule(Protocol):
    """A rule a pending dimension record must pass. Check returns its problems, or none."""

    def check(self, item: PendingDimensionRecord) -> list[str]: ...


@dataclass
class PendingDimensionRecordAllowedNameRule:
    allowed: list[str]

    def check(self, item: PendingDimensionRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is unknown"]
        return []


@dataclass
class PendingDimensionRecordRequiredNameRule:
    message: str

    def check(self, item: PendingDimensionRecord) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingDimensionRecordMinimumRangeRule:
    min: float
    max: float

    def check(self, item: PendingDimensionRecord) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingDimensionRecordCodeLengthRule:
    max_length: int

    def check(self, item: PendingDimensionRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingDimensionRecordNameLengthRule:
    max_length: int

    def check(self, item: PendingDimensionRecord) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingDimensionRecordValidator:
    """Runs every rule of a pending dimension record."""

    rules: list[PendingDimensionRecordRule]

    def validate(self, item: PendingDimensionRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingDimensionRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingDimensionRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_dimension_record_validator() -> PendingDimensionRecordValidator:
    return PendingDimensionRecordValidator(
        rules=[PendingDimensionRecordAllowedNameRule(allowed=["global", "batched", "default"]), PendingDimensionRecordRequiredNameRule(message="pending dimension record needs this field"), PendingDimensionRecordMinimumRangeRule(min=8.7, max=381.6), PendingDimensionRecordCodeLengthRule(max_length=3600), PendingDimensionRecordNameLengthRule(max_length=255)],
    )


class PendingDimensionRecordStore(Protocol):
    """Keeps pending dimension records by code."""

    def find(self, code: str) -> PendingDimensionRecord | None: ...

    def save(self, item: PendingDimensionRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingDimensionRecord]: ...


@dataclass
class MemoryPendingDimensionRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingDimensionRecord]
    order: list[str]

    def find(self, code: str) -> PendingDimensionRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingDimensionRecord) -> None:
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

    def list(self) -> list[PendingDimensionRecord]:
        out: list[PendingDimensionRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_dimension_record_store() -> PendingDimensionRecordStore:
    return MemoryPendingDimensionRecordStore(items={}, order=[])


@dataclass
class CachedPendingDimensionRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingDimensionRecordStore
    entries: dict[str, PendingDimensionRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingDimensionRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingDimensionRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingDimensionRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingDimensionRecord]:
        return self.inner.list()


def new_cached_pending_dimension_record_store(
    inner: MemoryPendingDimensionRecordStore,
    ttl: int,
    clock: Clock,
) -> PendingDimensionRecordStore:
    return CachedPendingDimensionRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingDimensionRecordQuery:
    """Selects pending dimension records. Empty fields match all."""

    name: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingDimensionRecord) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingDimensionRecord]) -> list[PendingDimensionRecord]:
        matched: list[PendingDimensionRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_dimension_records(
    store: PendingDimensionRecordStore,
    query: PendingDimensionRecordQuery,
) -> list[PendingDimensionRecord]:
    return query.apply(store.list())


class PendingDimensionRecordAdjuster(Protocol):
    """One step of the pending dimension record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingDimensionRecord, value: float) -> float: ...


@dataclass
class CapPendingDimensionRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingDimensionRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedPendingDimensionRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingDimensionRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentPendingDimensionRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingDimensionRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPendingDimensionRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingDimensionRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NamePendingDimensionRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: PendingDimensionRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PendingDimensionRecordEngine:
    """Runs the pending dimension record steps in order and keeps a trace of each."""

    steps: list[PendingDimensionRecordAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingDimensionRecord) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingDimensionRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_dimension_record_engine(flags: Registry) -> PendingDimensionRecordEngine:
    return PendingDimensionRecordEngine(
        steps=[CapPendingDimensionRecordAdjuster(cap=44270.0), FlaggedPendingDimensionRecordAdjuster(flags=flags, flag="pending-dimension-record-manual", percent=-8.1), PercentPendingDimensionRecordAdjuster(percent=16.8), RoundingPendingDimensionRecordAdjuster(step=0.5), NamePendingDimensionRecordAdjuster(factors={"central": 1.33})],
        trace=[],
        floor=0.9,
        ceiling=54464.3,
    )


def pending_dimension_record_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_pending_dimension_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def pending_dimension_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 46071.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 46071.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_pending_dimension_record_code(code: str) -> str:
    """Puts a pending dimension record code in its canonical PDR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PDR-"):
        return clean
    return f"PDR-{clean.replace(' ', '-')}"


def summarize_tiered_measure_slots_for_record(items: list[TieredMeasureSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_pending_dimension_records_from_slot(items: list[TieredMeasureSlot]) -> list[PendingDimensionRecord]:
    out: list[PendingDimensionRecord] = []
    for item in items:
        derived = new_pending_dimension_record(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def settle_pending_dimension_record(item: PendingDimensionRecord) -> str:
    return classify_tiered_measure_slot(item.adjusted_exposure())
