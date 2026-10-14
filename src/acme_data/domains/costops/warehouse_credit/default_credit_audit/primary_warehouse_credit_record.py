"""Primary warehouse credit records: the record, its validation rules, stores, calculation, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryWarehouseCreditRecordStatus(StrEnum):
    """Where a primary warehouse credit record is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PrimaryWarehouseCreditRecord:
    """The record of a primary warehouse credit record and its current status."""

    code: str
    name: str
    external_ref: str
    schema_version: int
    retries: int
    feature_name: str
    approved: bool
    notes: str
    channel: str
    ends_at: int
    unit: str
    status: PrimaryWarehouseCreditRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryWarehouseCreditRecordStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PrimaryWarehouseCreditRecordStatus) -> bool:
        match self.status:
            case PrimaryWarehouseCreditRecordStatus.IDLE:
                match next_:
                    case PrimaryWarehouseCreditRecordStatus.READY:
                        return True
                return False
            case PrimaryWarehouseCreditRecordStatus.WARMING:
                match next_:
                    case PrimaryWarehouseCreditRecordStatus.STOPPED:
                        return True
                return False
            case PrimaryWarehouseCreditRecordStatus.READY:
                match next_:
                    case PrimaryWarehouseCreditRecordStatus.DRAINING | PrimaryWarehouseCreditRecordStatus.STOPPED:
                        return True
                return False
            case PrimaryWarehouseCreditRecordStatus.DRAINING:
                return next_ == PrimaryWarehouseCreditRecordStatus.STOPPED
        return False

    def move_to(self, next_: PrimaryWarehouseCreditRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary warehouse credit record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{'primary warehouse credit record'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.ends_at) + float(self.schema_version), 2)

    def copy(self) -> PrimaryWarehouseCreditRecord:
        return PrimaryWarehouseCreditRecord(
            code=self.code,
            name=self.name,
            external_ref=self.external_ref,
            schema_version=self.schema_version,
            retries=self.retries,
            feature_name=self.feature_name,
            approved=self.approved,
            notes=self.notes,
            channel=self.channel,
            ends_at=self.ends_at,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_primary_warehouse_credit_record(code: str, name: str) -> PrimaryWarehouseCreditRecord:
    """Starts a primary warehouse credit record in status idle."""
    return PrimaryWarehouseCreditRecord(
        code=code,
        name=name,
        external_ref="",
        schema_version=0,
        retries=0,
        feature_name="",
        approved=False,
        notes="",
        channel="",
        ends_at=0,
        unit="",
        status=PrimaryWarehouseCreditRecordStatus.IDLE,
    )


class PrimaryWarehouseCreditRecordRule(Protocol):
    """A rule a primary warehouse credit record must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryWarehouseCreditRecord) -> list[str]: ...


@dataclass
class PrimaryWarehouseCreditRecordSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryWarehouseCreditRecord) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class PrimaryWarehouseCreditRecordNameLengthRule:
    max_length: int

    def check(self, item: PrimaryWarehouseCreditRecord) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryWarehouseCreditRecordRequiredExternalRefRule:
    message: str

    def check(self, item: PrimaryWarehouseCreditRecord) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryWarehouseCreditRecordApprovedGuardRule:
    limit: int

    def check(self, item: PrimaryWarehouseCreditRecord) -> list[str]:
        if item.approved and item.schema_version > self.limit:
            return [f"schema version {item.schema_version} exceeds {self.limit} while approved"]
        return []


@dataclass
class PrimaryWarehouseCreditRecordRequiredNameRule:
    message: str

    def check(self, item: PrimaryWarehouseCreditRecord) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryWarehouseCreditRecordCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryWarehouseCreditRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryWarehouseCreditRecordValidator:
    """Runs every rule of a primary warehouse credit record."""

    rules: list[PrimaryWarehouseCreditRecordRule]

    def validate(self, item: PrimaryWarehouseCreditRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryWarehouseCreditRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryWarehouseCreditRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_warehouse_credit_record_validator() -> PrimaryWarehouseCreditRecordValidator:
    return PrimaryWarehouseCreditRecordValidator(
        rules=[PrimaryWarehouseCreditRecordSchemaVersionRangeRule(min=80, max=80), PrimaryWarehouseCreditRecordNameLengthRule(max_length=32), PrimaryWarehouseCreditRecordRequiredExternalRefRule(message="primary warehouse credit record needs an entry"), PrimaryWarehouseCreditRecordApprovedGuardRule(limit=64), PrimaryWarehouseCreditRecordRequiredNameRule(message="primary warehouse credit record needs an entry"), PrimaryWarehouseCreditRecordCodePrefixRule(prefix="ACM")],
    )


class PrimaryWarehouseCreditRecordStore(Protocol):
    """Keeps primary warehouse credit records by code."""

    def find(self, code: str) -> PrimaryWarehouseCreditRecord | None: ...

    def save(self, item: PrimaryWarehouseCreditRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryWarehouseCreditRecord]: ...


@dataclass
class MemoryPrimaryWarehouseCreditRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryWarehouseCreditRecord]
    order: list[str]

    def find(self, code: str) -> PrimaryWarehouseCreditRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryWarehouseCreditRecord) -> None:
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

    def list(self) -> list[PrimaryWarehouseCreditRecord]:
        out: list[PrimaryWarehouseCreditRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_warehouse_credit_record_store() -> PrimaryWarehouseCreditRecordStore:
    return MemoryPrimaryWarehouseCreditRecordStore(items={}, order=[])


@dataclass
class CachedPrimaryWarehouseCreditRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryWarehouseCreditRecordStore
    entries: dict[str, PrimaryWarehouseCreditRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryWarehouseCreditRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryWarehouseCreditRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryWarehouseCreditRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryWarehouseCreditRecord]:
        return self.inner.list()


def new_cached_primary_warehouse_credit_record_store(
    inner: MemoryPrimaryWarehouseCreditRecordStore,
    ttl: int,
    clock: Clock,
) -> PrimaryWarehouseCreditRecordStore:
    return CachedPrimaryWarehouseCreditRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryWarehouseCreditRecordQuery:
    """Selects primary warehouse credit records. Empty fields match all."""

    channel: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryWarehouseCreditRecord) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryWarehouseCreditRecord]) -> list[PrimaryWarehouseCreditRecord]:
        matched: list[PrimaryWarehouseCreditRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_warehouse_credit_records(
    store: PrimaryWarehouseCreditRecordStore,
    query: PrimaryWarehouseCreditRecordQuery,
) -> list[PrimaryWarehouseCreditRecord]:
    return query.apply(store.list())


class PrimaryWarehouseCreditRecordAdjuster(Protocol):
    """One step of the primary warehouse credit record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryWarehouseCreditRecord, value: float) -> float: ...


@dataclass
class CapPrimaryWarehouseCreditRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryWarehouseCreditRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentPrimaryWarehouseCreditRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryWarehouseCreditRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelPrimaryWarehouseCreditRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: PrimaryWarehouseCreditRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredPrimaryWarehouseCreditRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryWarehouseCreditRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPrimaryWarehouseCreditRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryWarehouseCreditRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryWarehouseCreditRecordEngine:
    """Runs the primary warehouse credit record steps in order and keeps a trace of each."""

    steps: list[PrimaryWarehouseCreditRecordAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryWarehouseCreditRecord) -> float:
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

    def evaluate_all(self, items: list[PrimaryWarehouseCreditRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_warehouse_credit_record_engine() -> PrimaryWarehouseCreditRecordEngine:
    return PrimaryWarehouseCreditRecordEngine(
        steps=[CapPrimaryWarehouseCreditRecordAdjuster(cap=27497.0), PercentPrimaryWarehouseCreditRecordAdjuster(percent=-4.7), ChannelPrimaryWarehouseCreditRecordAdjuster(factors={"online": 1.16}), TieredPrimaryWarehouseCreditRecordAdjuster(bounds=[719.0, 4642.0, 6180.0], rates=[0.9, 1.11, 0.97]), RoundingPrimaryWarehouseCreditRecordAdjuster(step=0.25)],
        trace=[],
        floor=4.1,
        ceiling=61939.6,
    )


@dataclass
class PrimaryWarehouseCreditRecordReport:
    """Totals of primary warehouse credit records by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_primary_warehouse_credit_record_report(
    title: str,
    items: list[PrimaryWarehouseCreditRecord],
    clock: Clock,
) -> PrimaryWarehouseCreditRecordReport:
    groups: dict[str, list[PrimaryWarehouseCreditRecord]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryWarehouseCreditRecord] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return PrimaryWarehouseCreditRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryWarehouseCreditRecordWorkflow:
    """Moves primary warehouse credit records through their life cycle and keeps a journal of what it did."""

    store: PrimaryWarehouseCreditRecordStore
    validator: PrimaryWarehouseCreditRecordValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryWarehouseCreditRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary warehouse credit record {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryWarehouseCreditRecordStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary warehouse credit record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryWarehouseCreditRecordStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary warehouse credit record {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_primary_warehouse_credit_record_workflow(
    store: PrimaryWarehouseCreditRecordStore,
    clock: Clock,
) -> PrimaryWarehouseCreditRecordWorkflow:
    return PrimaryWarehouseCreditRecordWorkflow(
        store=store,
        validator=default_primary_warehouse_credit_record_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_warehouse_credit_record_engine(),
    )


def primary_warehouse_credit_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def normalize_primary_warehouse_credit_record_code(code: str) -> str:
    """Puts a primary warehouse credit record code in its canonical PWCR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PWCR-"):
        return clean
    return f"PWCR-{clean.replace(' ', '-')}"
