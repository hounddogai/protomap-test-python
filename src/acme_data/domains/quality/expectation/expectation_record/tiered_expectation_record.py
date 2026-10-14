"""Tiered expectation records: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.quarantine_request.primary_quarantine_override import (
    PrimaryQuarantineOverride,
)
from acme_data.domains.quality.quarantine.quarantine_request.quarantine_ledger import quarantine_ledger_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class TieredExpectationRecordStatus(StrEnum):
    """Where a tiered expectation record is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TieredExpectationRecord:
    """The record of a tiered expectation record and its current status."""

    code: str
    title: str
    pinned: bool
    bytes_scanned: int
    sample_rate: float
    region: str
    margin: float
    job_id: str
    status: TieredExpectationRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredExpectationRecordStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TieredExpectationRecordStatus) -> bool:
        match self.status:
            case TieredExpectationRecordStatus.PROPOSED:
                return next_ == TieredExpectationRecordStatus.APPROVED or next_ == TieredExpectationRecordStatus.WITHDRAWN
            case TieredExpectationRecordStatus.APPROVED:
                return next_ == TieredExpectationRecordStatus.REJECTED
            case TieredExpectationRecordStatus.REJECTED:
                return next_ == TieredExpectationRecordStatus.WITHDRAWN
        return False

    def move_to(self, next_: TieredExpectationRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered expectation record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_exposure(self) -> float:
        return round(self.margin - float(self.bytes_scanned), 2)

    def copy(self) -> TieredExpectationRecord:
        return TieredExpectationRecord(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            bytes_scanned=self.bytes_scanned,
            sample_rate=self.sample_rate,
            region=self.region,
            margin=self.margin,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_tiered_expectation_record(code: str, title: str) -> TieredExpectationRecord:
    """Starts a tiered expectation record in status proposed."""
    return TieredExpectationRecord(
        code=code,
        title=title,
        pinned=False,
        bytes_scanned=0,
        sample_rate=0.0,
        region="",
        margin=0.0,
        job_id="",
        status=TieredExpectationRecordStatus.PROPOSED,
    )


class TieredExpectationRecordRule(Protocol):
    """A rule a tiered expectation record must pass. Check returns its problems, or none."""

    def check(self, item: TieredExpectationRecord) -> list[str]: ...


@dataclass
class TieredExpectationRecordRegionLengthRule:
    max_length: int

    def check(self, item: TieredExpectationRecord) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredExpectationRecordRequiredTitleRule:
    message: str

    def check(self, item: TieredExpectationRecord) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredExpectationRecordJobIdLengthRule:
    max_length: int

    def check(self, item: TieredExpectationRecord) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredExpectationRecordValidator:
    """Runs every rule of a tiered expectation record."""

    rules: list[TieredExpectationRecordRule]

    def validate(self, item: TieredExpectationRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredExpectationRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredExpectationRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_expectation_record_validator() -> TieredExpectationRecordValidator:
    return TieredExpectationRecordValidator(
        rules=[TieredExpectationRecordRegionLengthRule(max_length=255), TieredExpectationRecordRequiredTitleRule(message="tiered expectation record needs a value"), TieredExpectationRecordJobIdLengthRule(max_length=120)],
    )


class TieredExpectationRecordStore(Protocol):
    """Keeps tiered expectation records by code."""

    def find(self, code: str) -> TieredExpectationRecord | None: ...

    def save(self, item: TieredExpectationRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredExpectationRecord]: ...


@dataclass
class MemoryTieredExpectationRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredExpectationRecord]
    order: list[str]

    def find(self, code: str) -> TieredExpectationRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredExpectationRecord) -> None:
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

    def list(self) -> list[TieredExpectationRecord]:
        out: list[TieredExpectationRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_expectation_record_store() -> TieredExpectationRecordStore:
    return MemoryTieredExpectationRecordStore(items={}, order=[])


@dataclass
class CachedTieredExpectationRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredExpectationRecordStore
    entries: dict[str, TieredExpectationRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredExpectationRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredExpectationRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredExpectationRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredExpectationRecord]:
        return self.inner.list()


def new_cached_tiered_expectation_record_store(
    inner: MemoryTieredExpectationRecordStore,
    ttl: int,
    clock: Clock,
) -> TieredExpectationRecordStore:
    return CachedTieredExpectationRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredExpectationRecordQuery:
    """Selects tiered expectation records. Empty fields match all."""

    region: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredExpectationRecord) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredExpectationRecord]) -> list[TieredExpectationRecord]:
        matched: list[TieredExpectationRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_expectation_records(
    store: TieredExpectationRecordStore,
    query: TieredExpectationRecordQuery,
) -> list[TieredExpectationRecord]:
    return query.apply(store.list())


class TieredExpectationRecordAdjuster(Protocol):
    """One step of the tiered expectation record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredExpectationRecord, value: float) -> float: ...


@dataclass
class PercentTieredExpectationRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredExpectationRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedTieredExpectationRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredExpectationRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionTieredExpectationRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: TieredExpectationRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapTieredExpectationRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredExpectationRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredExpectationRecordEngine:
    """Runs the tiered expectation record steps in order and keeps a trace of each."""

    steps: list[TieredExpectationRecordAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TieredExpectationRecord) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredExpectationRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tiered_expectation_record_engine(flags: Registry) -> TieredExpectationRecordEngine:
    return TieredExpectationRecordEngine(
        steps=[PercentTieredExpectationRecordAdjuster(percent=-3.4), FlaggedTieredExpectationRecordAdjuster(flags=flags, flag="tiered-expectation-record-weighted", percent=-0.5), RegionTieredExpectationRecordAdjuster(factors={"online": 1.08, "central": 0.88, "east": 1.0}), CapTieredExpectationRecordAdjuster(cap=20208.0)],
        trace=[],
        floor=3.0,
        ceiling=20827.5,
    )


@dataclass
class TieredExpectationRecordDesk:
    """Moves tiered expectation records through their life cycle and keeps a journal of what it did."""

    store: TieredExpectationRecordStore
    validator: TieredExpectationRecordValidator
    clock: Clock
    journal: list[str]
    engine: TieredExpectationRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered expectation record {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredExpectationRecordStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered expectation record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredExpectationRecordStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered expectation record {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_tiered_expectation_record_desk(
    store: TieredExpectationRecordStore,
    clock: Clock,
    flags: Registry,
) -> TieredExpectationRecordDesk:
    return TieredExpectationRecordDesk(
        store=store,
        validator=default_tiered_expectation_record_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_expectation_record_engine(flags),
    )


def tiered_expectation_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def tiered_expectation_record_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_primary_quarantine_overrides_for_record(items: list[PrimaryQuarantineOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_tiered_expectation_records_from_override(
    items: list[PrimaryQuarantineOverride],
) -> list[TieredExpectationRecord]:
    out: list[TieredExpectationRecord] = []
    for item in items:
        derived = new_tiered_expectation_record(item.code + "-copy", item.label())
        out.append(derived)
    return out


def apply_tiered_expectation_record(item: TieredExpectationRecord) -> float:
    return quarantine_ledger_weight(6, True)
