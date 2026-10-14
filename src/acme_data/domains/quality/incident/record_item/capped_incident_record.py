"""Capped incident records: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class CappedIncidentRecordStatus(StrEnum):
    """Where a capped incident record is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CappedIncidentRecord:
    """A capped incident record as the incident team keeps it."""

    code: str
    name: str
    window_days: int
    schema_version: int
    expires_at: int
    status: CappedIncidentRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedIncidentRecordStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CappedIncidentRecordStatus) -> bool:
        match self.status:
            case CappedIncidentRecordStatus.IDLE:
                return next_ == CappedIncidentRecordStatus.READY
            case CappedIncidentRecordStatus.WARMING:
                return next_ == CappedIncidentRecordStatus.STOPPED
            case CappedIncidentRecordStatus.READY:
                match next_:
                    case CappedIncidentRecordStatus.STOPPED:
                        return True
                return False
            case CappedIncidentRecordStatus.DRAINING:
                match next_:
                    case CappedIncidentRecordStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedIncidentRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped incident record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{'capped incident record'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.window_days) * float(self.schema_version), 2)

    def copy(self) -> CappedIncidentRecord:
        return CappedIncidentRecord(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            schema_version=self.schema_version,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_incident_record(code: str, name: str) -> CappedIncidentRecord:
    """Starts a capped incident record in status idle."""
    return CappedIncidentRecord(
        code=code,
        name=name,
        window_days=0,
        schema_version=0,
        expires_at=0,
        status=CappedIncidentRecordStatus.IDLE,
    )


class CappedIncidentRecordRule(Protocol):
    """A rule a capped incident record must pass. Check returns its problems, or none."""

    def check(self, item: CappedIncidentRecord) -> list[str]: ...


@dataclass
class CappedIncidentRecordSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: CappedIncidentRecord) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedIncidentRecordRequiredCodeRule:
    message: str

    def check(self, item: CappedIncidentRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedIncidentRecordWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: CappedIncidentRecord) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedIncidentRecordCodeLengthRule:
    max_length: int

    def check(self, item: CappedIncidentRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedIncidentRecordRequiredNameRule:
    message: str

    def check(self, item: CappedIncidentRecord) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedIncidentRecordValidator:
    """Runs every rule of a capped incident record."""

    rules: list[CappedIncidentRecordRule]

    def validate(self, item: CappedIncidentRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedIncidentRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedIncidentRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_incident_record_validator() -> CappedIncidentRecordValidator:
    return CappedIncidentRecordValidator(
        rules=[CappedIncidentRecordSchemaVersionRangeRule(min=64, max=80), CappedIncidentRecordRequiredCodeRule(message="capped incident record needs this field"), CappedIncidentRecordWindowDaysRangeRule(min=120, max=1000), CappedIncidentRecordCodeLengthRule(max_length=120), CappedIncidentRecordRequiredNameRule(message="capped incident record needs a value")],
    )


class CappedIncidentRecordStore(Protocol):
    """Keeps capped incident records by code."""

    def find(self, code: str) -> CappedIncidentRecord | None: ...

    def save(self, item: CappedIncidentRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedIncidentRecord]: ...


@dataclass
class MemoryCappedIncidentRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedIncidentRecord]
    order: list[str]

    def find(self, code: str) -> CappedIncidentRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedIncidentRecord) -> None:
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

    def list(self) -> list[CappedIncidentRecord]:
        out: list[CappedIncidentRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_incident_record_store() -> CappedIncidentRecordStore:
    return MemoryCappedIncidentRecordStore(items={}, order=[])


@dataclass
class CachedCappedIncidentRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedIncidentRecordStore
    entries: dict[str, CappedIncidentRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedIncidentRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedIncidentRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedIncidentRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedIncidentRecord]:
        return self.inner.list()


def new_cached_capped_incident_record_store(
    inner: MemoryCappedIncidentRecordStore,
    ttl: int,
    clock: Clock,
) -> CappedIncidentRecordStore:
    return CachedCappedIncidentRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedIncidentRecordQuery:
    """Selects capped incident records. Empty fields match all."""

    name: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedIncidentRecord) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedIncidentRecord]) -> list[CappedIncidentRecord]:
        matched: list[CappedIncidentRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_incident_records(
    store: CappedIncidentRecordStore,
    query: CappedIncidentRecordQuery,
) -> list[CappedIncidentRecord]:
    return query.apply(store.list())


class CappedIncidentRecordStep(Protocol):
    """One step of the capped incident record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedIncidentRecord, value: float) -> float: ...


@dataclass
class TieredCappedIncidentRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedIncidentRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapCappedIncidentRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedIncidentRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingCappedIncidentRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedIncidentRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CappedIncidentRecordEngine:
    """Runs the capped incident record steps in order and keeps a trace of each."""

    steps: list[CappedIncidentRecordStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedIncidentRecord) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[CappedIncidentRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_incident_record_engine() -> CappedIncidentRecordEngine:
    return CappedIncidentRecordEngine(
        steps=[TieredCappedIncidentRecordAdjuster(bounds=[1419.0, 3993.0, 7781.0], rates=[0.85, 0.95, 0.94]), CapCappedIncidentRecordAdjuster(cap=40191.0), RoundingCappedIncidentRecordAdjuster(step=0.5)],
        trace=[],
        floor=1.7,
        ceiling=32292.6,
    )


@dataclass
class CappedIncidentRecordWorkflow:
    """Moves capped incident records through their life cycle and keeps a journal of what it did."""

    store: CappedIncidentRecordStore
    validator: CappedIncidentRecordValidator
    clock: Clock
    journal: list[str]
    engine: CappedIncidentRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped incident record {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedIncidentRecordStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped incident record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedIncidentRecordStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped incident record {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_capped_incident_record_workflow(
    store: CappedIncidentRecordStore,
    clock: Clock,
) -> CappedIncidentRecordWorkflow:
    return CappedIncidentRecordWorkflow(
        store=store,
        validator=default_capped_incident_record_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_incident_record_engine(),
    )


def capped_incident_record_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_capped_incident_record(score: float) -> str:
    """Names the band a capped incident record score falls in."""
    if score < 77.5:
        return "medium"
    if score < 83.9:
        return "minimal"
    if score < 87.4:
        return "low"
    if score < 93.4:
        return "high"
    return "elevated"
