"""Masking rule records: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class MaskingRuleRecordStatus(StrEnum):
    """Where a masking rule record is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class MaskingRuleRecord:
    """A masking rule record. Its code is unique within a tenant."""

    code: str
    label: str
    rate: float
    notes: str
    name: str
    region: str
    capacity: int
    archived: bool
    duration_minutes: int
    reviewer: str
    amount: float
    status: MaskingRuleRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRuleRecordStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: MaskingRuleRecordStatus) -> bool:
        match self.status:
            case MaskingRuleRecordStatus.CREATED:
                match next_:
                    case MaskingRuleRecordStatus.VALIDATED | MaskingRuleRecordStatus.PUBLISHED:
                        return True
                return False
            case MaskingRuleRecordStatus.VALIDATED:
                return next_ == MaskingRuleRecordStatus.PUBLISHED or next_ == MaskingRuleRecordStatus.RETIRED
            case MaskingRuleRecordStatus.PUBLISHED:
                return next_ == MaskingRuleRecordStatus.RETIRED
        return False

    def move_to(self, next_: MaskingRuleRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_load(self) -> float:
        return round(self.rate * float(self.duration_minutes), 2)

    def copy(self) -> MaskingRuleRecord:
        return MaskingRuleRecord(
            code=self.code,
            label=self.label,
            rate=self.rate,
            notes=self.notes,
            name=self.name,
            region=self.region,
            capacity=self.capacity,
            archived=self.archived,
            duration_minutes=self.duration_minutes,
            reviewer=self.reviewer,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_masking_rule_record(code: str, label: str) -> MaskingRuleRecord:
    """Starts a masking rule record in status created."""
    return MaskingRuleRecord(
        code=code,
        label=label,
        rate=0.0,
        notes="",
        name="",
        region="",
        capacity=0,
        archived=False,
        duration_minutes=0,
        reviewer="",
        amount=0.0,
        status=MaskingRuleRecordStatus.CREATED,
    )


class MaskingRuleRecordRule(Protocol):
    """A rule a masking rule record must pass. Check returns its problems, or none."""

    def check(self, item: MaskingRuleRecord) -> list[str]: ...


@dataclass
class MaskingRuleRecordRateRangeRule:
    min: float
    max: float

    def check(self, item: MaskingRuleRecord) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MaskingRuleRecordRequiredNameRule:
    message: str

    def check(self, item: MaskingRuleRecord) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleRecordDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: MaskingRuleRecord) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class MaskingRuleRecordNameLengthRule:
    max_length: int

    def check(self, item: MaskingRuleRecord) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRuleRecordRequiredCodeRule:
    message: str

    def check(self, item: MaskingRuleRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleRecordValidator:
    """Runs every rule of a masking rule record."""

    rules: list[MaskingRuleRecordRule]

    def validate(self, item: MaskingRuleRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MaskingRuleRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MaskingRuleRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_masking_rule_record_validator() -> MaskingRuleRecordValidator:
    return MaskingRuleRecordValidator(
        rules=[MaskingRuleRecordRateRangeRule(min=8.9, max=2879.2), MaskingRuleRecordRequiredNameRule(message="masking rule record needs this field"), MaskingRuleRecordDurationMinutesRangeRule(min=32, max=1000), MaskingRuleRecordNameLengthRule(max_length=16), MaskingRuleRecordRequiredCodeRule(message="masking rule record needs an entry")],
    )


class MaskingRuleRecordStore(Protocol):
    """Keeps masking rule records by code."""

    def find(self, code: str) -> MaskingRuleRecord | None: ...

    def save(self, item: MaskingRuleRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MaskingRuleRecord]: ...


@dataclass
class MemoryMaskingRuleRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MaskingRuleRecord]
    order: list[str]

    def find(self, code: str) -> MaskingRuleRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MaskingRuleRecord) -> None:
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

    def list(self) -> list[MaskingRuleRecord]:
        out: list[MaskingRuleRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_masking_rule_record_store() -> MaskingRuleRecordStore:
    return MemoryMaskingRuleRecordStore(items={}, order=[])


@dataclass
class CachedMaskingRuleRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMaskingRuleRecordStore
    entries: dict[str, MaskingRuleRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MaskingRuleRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MaskingRuleRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MaskingRuleRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MaskingRuleRecord]:
        return self.inner.list()


def new_cached_masking_rule_record_store(
    inner: MemoryMaskingRuleRecordStore,
    ttl: int,
    clock: Clock,
) -> MaskingRuleRecordStore:
    return CachedMaskingRuleRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MaskingRuleRecordQuery:
    """Selects masking rule records. Empty fields match all."""

    region: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: MaskingRuleRecord) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MaskingRuleRecord]) -> list[MaskingRuleRecord]:
        matched: list[MaskingRuleRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_masking_rule_records(
    store: MaskingRuleRecordStore,
    query: MaskingRuleRecordQuery,
) -> list[MaskingRuleRecord]:
    return query.apply(store.list())


class MaskingRuleRecordModifier(Protocol):
    """One step of the masking rule record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MaskingRuleRecord, value: float) -> float: ...


@dataclass
class MaskingRuleRecordAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: MaskingRuleRecord, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class PercentMaskingRuleRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MaskingRuleRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionMaskingRuleRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: MaskingRuleRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumMaskingRuleRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MaskingRuleRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class MaskingRuleRecordEngine:
    """Runs the masking rule record steps in order and keeps a trace of each."""

    steps: list[MaskingRuleRecordModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: MaskingRuleRecord) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[MaskingRuleRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_masking_rule_record_engine() -> MaskingRuleRecordEngine:
    return MaskingRuleRecordEngine(
        steps=[MaskingRuleRecordAmountOffsetAdjuster(weight=1.25), PercentMaskingRuleRecordAdjuster(percent=-22.2), RegionMaskingRuleRecordAdjuster(factors={"south": 1.03}), MinimumMaskingRuleRecordAdjuster(minimum=17.7)],
        trace=[],
        floor=1.1,
        ceiling=35598.3,
    )


@dataclass
class MaskingRuleRecordWorkflow:
    """Moves masking rule records through their life cycle and keeps a journal of what it did."""

    store: MaskingRuleRecordStore
    validator: MaskingRuleRecordValidator
    clock: Clock
    journal: list[str]
    engine: MaskingRuleRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule record {code} not found")
        self.validator.require_valid(item)
        item.move_to(MaskingRuleRecordStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MaskingRuleRecordStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule record {code} not found")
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


def new_masking_rule_record_workflow(store: MaskingRuleRecordStore, clock: Clock) -> MaskingRuleRecordWorkflow:
    return MaskingRuleRecordWorkflow(
        store=store,
        validator=default_masking_rule_record_validator(),
        clock=clock,
        journal=[],
        engine=default_masking_rule_record_engine(),
    )


def masking_rule_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def normalize_masking_rule_record_code(code: str) -> str:
    """Puts a masking rule record code in its canonical MRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MRR-"):
        return clean
    return f"MRR-{clean.replace(' ', '-')}"


def masking_rule_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.48
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_masking_rule_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("masking-rule-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
