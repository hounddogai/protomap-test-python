"""Fallback evaluation records: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.pending_evaluation_segment.evaluation_claim import EvaluationClaim
from acme_data.domains.mlops.evaluation.pending_evaluation_segment.regional_evaluation_segment import (
    regional_evaluation_segment_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class FallbackEvaluationRecordStatus(StrEnum):
    """Where a fallback evaluation record is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackEvaluationRecord:
    """One fallback evaluation record, with what the planners need to act on it."""

    code: str
    label: str
    job_id: str
    created_at: int
    priority: int
    currency: str
    summary: str
    status: FallbackEvaluationRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackEvaluationRecordStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackEvaluationRecordStatus) -> bool:
        match self.status:
            case FallbackEvaluationRecordStatus.CREATED:
                match next_:
                    case FallbackEvaluationRecordStatus.VALIDATED | FallbackEvaluationRecordStatus.PUBLISHED:
                        return True
                return False
            case FallbackEvaluationRecordStatus.VALIDATED:
                return next_ == FallbackEvaluationRecordStatus.RETIRED
            case FallbackEvaluationRecordStatus.PUBLISHED:
                return next_ == FallbackEvaluationRecordStatus.RETIRED
        return False

    def move_to(self, next_: FallbackEvaluationRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback evaluation record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_volume(self) -> float:
        return round(float(self.priority) * float(self.created_at), 2)

    def copy(self) -> FallbackEvaluationRecord:
        return FallbackEvaluationRecord(
            code=self.code,
            label=self.label,
            job_id=self.job_id,
            created_at=self.created_at,
            priority=self.priority,
            currency=self.currency,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_fallback_evaluation_record(code: str, label: str) -> FallbackEvaluationRecord:
    """Starts a fallback evaluation record in status created."""
    return FallbackEvaluationRecord(
        code=code,
        label=label,
        job_id="",
        created_at=0,
        priority=0,
        currency="",
        summary="",
        status=FallbackEvaluationRecordStatus.CREATED,
    )


class FallbackEvaluationRecordRule(Protocol):
    """A rule a fallback evaluation record must pass. Check returns its problems, or none."""

    def check(self, item: FallbackEvaluationRecord) -> list[str]: ...


@dataclass
class FallbackEvaluationRecordCodeLengthRule:
    max_length: int

    def check(self, item: FallbackEvaluationRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackEvaluationRecordRequiredLabelRule:
    message: str

    def check(self, item: FallbackEvaluationRecord) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackEvaluationRecordRequiredCodeRule:
    message: str

    def check(self, item: FallbackEvaluationRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackEvaluationRecordValidator:
    """Runs every rule of a fallback evaluation record."""

    rules: list[FallbackEvaluationRecordRule]

    def validate(self, item: FallbackEvaluationRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackEvaluationRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackEvaluationRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_evaluation_record_validator() -> FallbackEvaluationRecordValidator:
    return FallbackEvaluationRecordValidator(
        rules=[FallbackEvaluationRecordCodeLengthRule(max_length=80), FallbackEvaluationRecordRequiredLabelRule(message="fallback evaluation record needs a value"), FallbackEvaluationRecordRequiredCodeRule(message="fallback evaluation record needs an entry")],
    )


class FallbackEvaluationRecordStore(Protocol):
    """Keeps fallback evaluation records by code."""

    def find(self, code: str) -> FallbackEvaluationRecord | None: ...

    def save(self, item: FallbackEvaluationRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackEvaluationRecord]: ...


@dataclass
class MemoryFallbackEvaluationRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackEvaluationRecord]
    order: list[str]

    def find(self, code: str) -> FallbackEvaluationRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackEvaluationRecord) -> None:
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

    def list(self) -> list[FallbackEvaluationRecord]:
        out: list[FallbackEvaluationRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_evaluation_record_store() -> FallbackEvaluationRecordStore:
    return MemoryFallbackEvaluationRecordStore(items={}, order=[])


@dataclass
class CachedFallbackEvaluationRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackEvaluationRecordStore
    entries: dict[str, FallbackEvaluationRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackEvaluationRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackEvaluationRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackEvaluationRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackEvaluationRecord]:
        return self.inner.list()


def new_cached_fallback_evaluation_record_store(
    inner: MemoryFallbackEvaluationRecordStore,
    ttl: int,
    clock: Clock,
) -> FallbackEvaluationRecordStore:
    return CachedFallbackEvaluationRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackEvaluationRecordQuery:
    """Selects fallback evaluation records. Empty fields match all."""

    label: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackEvaluationRecord) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackEvaluationRecord]) -> list[FallbackEvaluationRecord]:
        matched: list[FallbackEvaluationRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_evaluation_records(
    store: FallbackEvaluationRecordStore,
    query: FallbackEvaluationRecordQuery,
) -> list[FallbackEvaluationRecord]:
    return query.apply(store.list())


class FallbackEvaluationRecordFactor(Protocol):
    """One step of the fallback evaluation record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackEvaluationRecord, value: float) -> float: ...


@dataclass
class PercentFallbackEvaluationRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackEvaluationRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredFallbackEvaluationRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackEvaluationRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FallbackEvaluationRecordPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: FallbackEvaluationRecord, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class FlaggedFallbackEvaluationRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackEvaluationRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackEvaluationRecordEngine:
    """Runs the fallback evaluation record steps in order and keeps a trace of each."""

    steps: list[FallbackEvaluationRecordFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackEvaluationRecord) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackEvaluationRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_evaluation_record_engine(flags: Registry) -> FallbackEvaluationRecordEngine:
    return FallbackEvaluationRecordEngine(
        steps=[PercentFallbackEvaluationRecordAdjuster(percent=0.5), TieredFallbackEvaluationRecordAdjuster(bounds=[1951.0, 2309.0, 3684.0], rates=[1.09, 0.91, 0.9]), FallbackEvaluationRecordPriorityOffsetAdjuster(weight=0.56), FlaggedFallbackEvaluationRecordAdjuster(flags=flags, flag="fallback-evaluation-record-pending", percent=2.1)],
        trace=[],
        floor=1.0,
        ceiling=41560.9,
    )


@dataclass
class FallbackEvaluationRecordManager:
    """Moves fallback evaluation records through their life cycle and keeps a journal of what it did."""

    store: FallbackEvaluationRecordStore
    validator: FallbackEvaluationRecordValidator
    clock: Clock
    journal: list[str]
    engine: FallbackEvaluationRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback evaluation record {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackEvaluationRecordStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback evaluation record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackEvaluationRecordStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback evaluation record {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_fallback_evaluation_record_manager(
    store: FallbackEvaluationRecordStore,
    clock: Clock,
    flags: Registry,
) -> FallbackEvaluationRecordManager:
    return FallbackEvaluationRecordManager(
        store=store,
        validator=default_fallback_evaluation_record_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_evaluation_record_engine(flags),
    )


def fallback_evaluation_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 2483.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 2483.0:
            break
        spent += amount
        accepted += 1
    return accepted


def fallback_evaluation_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.7
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_fallback_evaluation_record_code(code: str) -> str:
    """Puts a fallback evaluation record code in its canonical FER- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FER-"):
        return clean
    return f"FER-{clean.replace(' ', '-')}"


def probe_fallback_evaluation_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-evaluation-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_evaluation_claims_for_record(items: list[EvaluationClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_fallback_evaluation_records_from_claim(items: list[EvaluationClaim]) -> list[FallbackEvaluationRecord]:
    out: list[FallbackEvaluationRecord] = []
    for item in items:
        derived = new_fallback_evaluation_record(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def split_fallback_evaluation_record(item: FallbackEvaluationRecord) -> float:
    return regional_evaluation_segment_weight(2, True)
