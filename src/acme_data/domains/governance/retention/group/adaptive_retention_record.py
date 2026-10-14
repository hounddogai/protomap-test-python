"""Adaptive retention records: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class AdaptiveRetentionRecordStatus(StrEnum):
    """Where a adaptive retention record is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AdaptiveRetentionRecord:
    """A adaptive retention record. Its code is unique within a tenant."""

    code: str
    title: str
    column: str
    label: str
    external_ref: str
    quantity: int
    status: AdaptiveRetentionRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveRetentionRecordStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveRetentionRecordStatus) -> bool:
        match self.status:
            case AdaptiveRetentionRecordStatus.IDLE:
                match next_:
                    case AdaptiveRetentionRecordStatus.DRAINING:
                        return True
                return False
            case AdaptiveRetentionRecordStatus.WARMING:
                return next_ == AdaptiveRetentionRecordStatus.DRAINING
            case AdaptiveRetentionRecordStatus.READY:
                return next_ == AdaptiveRetentionRecordStatus.STOPPED
            case AdaptiveRetentionRecordStatus.DRAINING:
                match next_:
                    case AdaptiveRetentionRecordStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveRetentionRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive retention record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> AdaptiveRetentionRecord:
        return AdaptiveRetentionRecord(
            code=self.code,
            title=self.title,
            column=self.column,
            label=self.label,
            external_ref=self.external_ref,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_retention_record(code: str, title: str) -> AdaptiveRetentionRecord:
    """Starts a adaptive retention record in status idle."""
    return AdaptiveRetentionRecord(
        code=code,
        title=title,
        column="",
        label="",
        external_ref="",
        quantity=0,
        status=AdaptiveRetentionRecordStatus.IDLE,
    )


class AdaptiveRetentionRecordRule(Protocol):
    """A rule a adaptive retention record must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveRetentionRecord) -> list[str]: ...


@dataclass
class AdaptiveRetentionRecordTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveRetentionRecord) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveRetentionRecordRequiredTitleRule:
    message: str

    def check(self, item: AdaptiveRetentionRecord) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveRetentionRecordLabelLengthRule:
    max_length: int

    def check(self, item: AdaptiveRetentionRecord) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveRetentionRecordRequiredLabelRule:
    message: str

    def check(self, item: AdaptiveRetentionRecord) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveRetentionRecordValidator:
    """Runs every rule of a adaptive retention record."""

    rules: list[AdaptiveRetentionRecordRule]

    def validate(self, item: AdaptiveRetentionRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveRetentionRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveRetentionRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_retention_record_validator() -> AdaptiveRetentionRecordValidator:
    return AdaptiveRetentionRecordValidator(
        rules=[AdaptiveRetentionRecordTitleLengthRule(max_length=255), AdaptiveRetentionRecordRequiredTitleRule(message="adaptive retention record needs a value"), AdaptiveRetentionRecordLabelLengthRule(max_length=1000), AdaptiveRetentionRecordRequiredLabelRule(message="adaptive retention record needs this field")],
    )


class AdaptiveRetentionRecordStore(Protocol):
    """Keeps adaptive retention records by code."""

    def find(self, code: str) -> AdaptiveRetentionRecord | None: ...

    def save(self, item: AdaptiveRetentionRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveRetentionRecord]: ...


@dataclass
class MemoryAdaptiveRetentionRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveRetentionRecord]
    order: list[str]

    def find(self, code: str) -> AdaptiveRetentionRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveRetentionRecord) -> None:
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

    def list(self) -> list[AdaptiveRetentionRecord]:
        out: list[AdaptiveRetentionRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_retention_record_store() -> AdaptiveRetentionRecordStore:
    return MemoryAdaptiveRetentionRecordStore(items={}, order=[])


@dataclass
class CachedAdaptiveRetentionRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveRetentionRecordStore
    entries: dict[str, AdaptiveRetentionRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveRetentionRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveRetentionRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveRetentionRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveRetentionRecord]:
        return self.inner.list()


def new_cached_adaptive_retention_record_store(
    inner: MemoryAdaptiveRetentionRecordStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveRetentionRecordStore:
    return CachedAdaptiveRetentionRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveRetentionRecordQuery:
    """Selects adaptive retention records. Empty fields match all."""

    title: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveRetentionRecord) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveRetentionRecord]) -> list[AdaptiveRetentionRecord]:
        matched: list[AdaptiveRetentionRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_retention_records(
    store: AdaptiveRetentionRecordStore,
    query: AdaptiveRetentionRecordQuery,
) -> list[AdaptiveRetentionRecord]:
    return query.apply(store.list())


class AdaptiveRetentionRecordModifier(Protocol):
    """One step of the adaptive retention record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveRetentionRecord, value: float) -> float: ...


@dataclass
class TieredAdaptiveRetentionRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveRetentionRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleAdaptiveRetentionRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: AdaptiveRetentionRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedAdaptiveRetentionRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveRetentionRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapAdaptiveRetentionRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveRetentionRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AdaptiveRetentionRecordEngine:
    """Runs the adaptive retention record steps in order and keeps a trace of each."""

    steps: list[AdaptiveRetentionRecordModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveRetentionRecord) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveRetentionRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_retention_record_engine(flags: Registry) -> AdaptiveRetentionRecordEngine:
    return AdaptiveRetentionRecordEngine(
        steps=[TieredAdaptiveRetentionRecordAdjuster(bounds=[890.0, 2433.0, 4574.0, 6104.0], rates=[0.81, 0.9, 1.02, 0.85]), TitleAdaptiveRetentionRecordAdjuster(factors={"south": 1.21}), FlaggedAdaptiveRetentionRecordAdjuster(flags=flags, flag="adaptive-retention-record-scheduled", percent=-1.5), CapAdaptiveRetentionRecordAdjuster(cap=25771.0)],
        trace=[],
        floor=0.5,
        ceiling=60217.8,
    )


@dataclass
class AdaptiveRetentionRecordService:
    """Moves adaptive retention records through their life cycle and keeps a journal of what it did."""

    store: AdaptiveRetentionRecordStore
    validator: AdaptiveRetentionRecordValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveRetentionRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive retention record {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveRetentionRecordStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive retention record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveRetentionRecordStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive retention record {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_adaptive_retention_record_service(
    store: AdaptiveRetentionRecordStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveRetentionRecordService:
    return AdaptiveRetentionRecordService(
        store=store,
        validator=default_adaptive_retention_record_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_retention_record_engine(flags),
    )


def probe_adaptive_retention_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-retention-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_adaptive_retention_record_code(code: str) -> str:
    """Puts a adaptive retention record code in its canonical ARR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ARR-"):
        return clean
    return f"ARR-{clean.replace(' ', '-')}"


def merge_adaptive_retention_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
