"""Training run records: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class TrainingRunRecordStatus(StrEnum):
    """Where a training run record is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TrainingRunRecord:
    """The record of a training run record and its current status."""

    code: str
    title: str
    active: bool
    batch_size: int
    margin: float
    notes: str
    revision: int
    priority: int
    weight: float
    status: TrainingRunRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunRecordStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TrainingRunRecordStatus) -> bool:
        match self.status:
            case TrainingRunRecordStatus.PROPOSED:
                return next_ == TrainingRunRecordStatus.APPROVED or next_ == TrainingRunRecordStatus.REJECTED
            case TrainingRunRecordStatus.APPROVED:
                match next_:
                    case TrainingRunRecordStatus.REJECTED:
                        return True
                return False
            case TrainingRunRecordStatus.REJECTED:
                return next_ == TrainingRunRecordStatus.WITHDRAWN
        return False

    def move_to(self, next_: TrainingRunRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_exposure(self) -> float:
        return round(self.margin * float(self.revision), 2)

    def copy(self) -> TrainingRunRecord:
        return TrainingRunRecord(
            code=self.code,
            title=self.title,
            active=self.active,
            batch_size=self.batch_size,
            margin=self.margin,
            notes=self.notes,
            revision=self.revision,
            priority=self.priority,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_training_run_record(code: str, title: str) -> TrainingRunRecord:
    """Starts a training run record in status proposed."""
    return TrainingRunRecord(
        code=code,
        title=title,
        active=False,
        batch_size=0,
        margin=0.0,
        notes="",
        revision=0,
        priority=0,
        weight=0.0,
        status=TrainingRunRecordStatus.PROPOSED,
    )


class TrainingRunRecordRule(Protocol):
    """A rule a training run record must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunRecord) -> list[str]: ...


@dataclass
class TrainingRunRecordRequiredTitleRule:
    message: str

    def check(self, item: TrainingRunRecord) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunRecordPriorityRangeRule:
    min: int
    max: int

    def check(self, item: TrainingRunRecord) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TrainingRunRecordAllowedTitleRule:
    allowed: list[str]

    def check(self, item: TrainingRunRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is too long"]
        return []


@dataclass
class TrainingRunRecordActiveGuardRule:
    limit: int

    def check(self, item: TrainingRunRecord) -> list[str]:
        if item.active and item.batch_size > self.limit:
            return [f"batch size {item.batch_size} exceeds {self.limit} while active"]
        return []


@dataclass
class TrainingRunRecordMarginRangeRule:
    min: float
    max: float

    def check(self, item: TrainingRunRecord) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TrainingRunRecordValidator:
    """Runs every rule of a training run record."""

    rules: list[TrainingRunRecordRule]

    def validate(self, item: TrainingRunRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TrainingRunRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_record_validator() -> TrainingRunRecordValidator:
    return TrainingRunRecordValidator(
        rules=[TrainingRunRecordRequiredTitleRule(message="training run record needs an entry"), TrainingRunRecordPriorityRangeRule(min=120, max=1000), TrainingRunRecordAllowedTitleRule(allowed=["scheduled"]), TrainingRunRecordActiveGuardRule(limit=1000), TrainingRunRecordMarginRangeRule(min=5.9, max=218.8)],
    )


class TrainingRunRecordStore(Protocol):
    """Keeps training run records by code."""

    def find(self, code: str) -> TrainingRunRecord | None: ...

    def save(self, item: TrainingRunRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TrainingRunRecord]: ...


@dataclass
class MemoryTrainingRunRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TrainingRunRecord]
    order: list[str]

    def find(self, code: str) -> TrainingRunRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TrainingRunRecord) -> None:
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

    def list(self) -> list[TrainingRunRecord]:
        out: list[TrainingRunRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_training_run_record_store() -> TrainingRunRecordStore:
    return MemoryTrainingRunRecordStore(items={}, order=[])


@dataclass
class CachedTrainingRunRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTrainingRunRecordStore
    entries: dict[str, TrainingRunRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TrainingRunRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TrainingRunRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TrainingRunRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TrainingRunRecord]:
        return self.inner.list()


def new_cached_training_run_record_store(
    inner: MemoryTrainingRunRecordStore,
    ttl: int,
    clock: Clock,
) -> TrainingRunRecordStore:
    return CachedTrainingRunRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TrainingRunRecordQuery:
    """Selects training run records. Empty fields match all."""

    title: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: TrainingRunRecord) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TrainingRunRecord]) -> list[TrainingRunRecord]:
        matched: list[TrainingRunRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_training_run_records(
    store: TrainingRunRecordStore,
    query: TrainingRunRecordQuery,
) -> list[TrainingRunRecord]:
    return query.apply(store.list())


class TrainingRunRecordFactor(Protocol):
    """One step of the training run record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TrainingRunRecord, value: float) -> float: ...


@dataclass
class TitleTrainingRunRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: TrainingRunRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TrainingRunRecordBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: TrainingRunRecord, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class MinimumTrainingRunRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TrainingRunRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TrainingRunRecordEngine:
    """Runs the training run record steps in order and keeps a trace of each."""

    steps: list[TrainingRunRecordFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TrainingRunRecord) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[TrainingRunRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_training_run_record_engine() -> TrainingRunRecordEngine:
    return TrainingRunRecordEngine(
        steps=[TitleTrainingRunRecordAdjuster(factors={"east": 1.4, "north": 1.13, "west": 1.1}), TrainingRunRecordBatchSizeOffsetAdjuster(weight=0.99), MinimumTrainingRunRecordAdjuster(minimum=30.1)],
        trace=[],
        floor=2.8,
        ceiling=17991.3,
    )


@dataclass
class TrainingRunRecordCoordinator:
    """Moves training run records through their life cycle and keeps a journal of what it did."""

    store: TrainingRunRecordStore
    validator: TrainingRunRecordValidator
    clock: Clock
    journal: list[str]
    engine: TrainingRunRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run record {code} not found")
        self.validator.require_valid(item)
        item.move_to(TrainingRunRecordStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TrainingRunRecordStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run record {code} not found")
        result = self.engine.compute(item)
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


def new_training_run_record_coordinator(
    store: TrainingRunRecordStore,
    clock: Clock,
) -> TrainingRunRecordCoordinator:
    return TrainingRunRecordCoordinator(
        store=store,
        validator=default_training_run_record_validator(),
        clock=clock,
        journal=[],
        engine=default_training_run_record_engine(),
    )


def training_run_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.95
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def training_run_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 10782.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 10782.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_training_run_record(score: float) -> str:
    """Names the band a training run record score falls in."""
    if score < 29.1:
        return "ok"
    if score < 44.2:
        return "watch"
    if score < 80.2:
        return "high"
    if score < 90.0:
        return "minimal"
    return "low"


def normalize_training_run_record_code(code: str) -> str:
    """Puts a training run record code in its canonical TRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TRR-"):
        return clean
    return f"TRR-{clean.replace(' ', '-')}"
