"""Dead letter reservations: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.ledger.topic_plan import TopicPlan, normalize_topic_plan_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class DeadLetterReservationStatus(StrEnum):
    """Where a dead letter reservation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DeadLetterReservation:
    """A dead letter reservation. Its code is unique within a tenant."""

    code: str
    title: str
    amount: float
    duration_minutes: int
    description: str
    schema_version: int
    tags: list[str]
    notes: str
    status: DeadLetterReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterReservationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterReservationStatus) -> bool:
        match self.status:
            case DeadLetterReservationStatus.PLANNED:
                match next_:
                    case DeadLetterReservationStatus.SCHEDULED | DeadLetterReservationStatus.CANCELLED:
                        return True
                return False
            case DeadLetterReservationStatus.SCHEDULED:
                match next_:
                    case DeadLetterReservationStatus.IN_PROGRESS | DeadLetterReservationStatus.COMPLETED:
                        return True
                return False
            case DeadLetterReservationStatus.IN_PROGRESS:
                return next_ == DeadLetterReservationStatus.COMPLETED or next_ == DeadLetterReservationStatus.CANCELLED
            case DeadLetterReservationStatus.COMPLETED:
                match next_:
                    case DeadLetterReservationStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DeadLetterReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_load(self) -> float:
        return round(float(self.duration_minutes) - float(self.schema_version), 2)

    def copy(self) -> DeadLetterReservation:
        return DeadLetterReservation(
            code=self.code,
            title=self.title,
            amount=self.amount,
            duration_minutes=self.duration_minutes,
            description=self.description,
            schema_version=self.schema_version,
            tags=self.tags,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_dead_letter_reservation(code: str, title: str) -> DeadLetterReservation:
    """Starts a dead letter reservation in status planned."""
    return DeadLetterReservation(
        code=code,
        title=title,
        amount=0.0,
        duration_minutes=0,
        description="",
        schema_version=0,
        tags=[],
        notes="",
        status=DeadLetterReservationStatus.PLANNED,
    )


class DeadLetterReservationRule(Protocol):
    """A rule a dead letter reservation must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterReservation) -> list[str]: ...


@dataclass
class DeadLetterReservationAllowedTitleRule:
    allowed: list[str]

    def check(self, item: DeadLetterReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is expired"]
        return []


@dataclass
class DeadLetterReservationRequiredNotesRule:
    message: str

    def check(self, item: DeadLetterReservation) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterReservationSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: DeadLetterReservation) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class DeadLetterReservationValidator:
    """Runs every rule of a dead letter reservation."""

    rules: list[DeadLetterReservationRule]

    def validate(self, item: DeadLetterReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeadLetterReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_reservation_validator() -> DeadLetterReservationValidator:
    return DeadLetterReservationValidator(
        rules=[DeadLetterReservationAllowedTitleRule(allowed=[]), DeadLetterReservationRequiredNotesRule(message="dead letter reservation needs an entry"), DeadLetterReservationSchemaVersionRangeRule(min=1000, max=86400)],
    )


class DeadLetterReservationStore(Protocol):
    """Keeps dead letter reservations by code."""

    def find(self, code: str) -> DeadLetterReservation | None: ...

    def save(self, item: DeadLetterReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterReservation]: ...


@dataclass
class MemoryDeadLetterReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterReservation]
    order: list[str]

    def find(self, code: str) -> DeadLetterReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterReservation) -> None:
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

    def list(self) -> list[DeadLetterReservation]:
        out: list[DeadLetterReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_reservation_store() -> DeadLetterReservationStore:
    return MemoryDeadLetterReservationStore(items={}, order=[])


@dataclass
class CachedDeadLetterReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterReservationStore
    entries: dict[str, DeadLetterReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterReservation]:
        return self.inner.list()


def new_cached_dead_letter_reservation_store(
    inner: MemoryDeadLetterReservationStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterReservationStore:
    return CachedDeadLetterReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DeadLetterReservationQuery:
    """Selects dead letter reservations. Empty fields match all."""

    title: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterReservation) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterReservation]) -> list[DeadLetterReservation]:
        matched: list[DeadLetterReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_reservations(
    store: DeadLetterReservationStore,
    query: DeadLetterReservationQuery,
) -> list[DeadLetterReservation]:
    return query.apply(store.list())


class DeadLetterReservationAdjuster(Protocol):
    """One step of the dead letter reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeadLetterReservation, value: float) -> float: ...


@dataclass
class DeadLetterReservationSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: DeadLetterReservation, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class CapDeadLetterReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeadLetterReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingDeadLetterReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeadLetterReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentDeadLetterReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeadLetterReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DeadLetterReservationEngine:
    """Runs the dead letter reservation steps in order and keeps a trace of each."""

    steps: list[DeadLetterReservationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DeadLetterReservation) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DeadLetterReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_dead_letter_reservation_engine() -> DeadLetterReservationEngine:
    return DeadLetterReservationEngine(
        steps=[DeadLetterReservationSchemaVersionOffsetAdjuster(weight=0.21), CapDeadLetterReservationAdjuster(cap=29269.0), RoundingDeadLetterReservationAdjuster(step=5.0), PercentDeadLetterReservationAdjuster(percent=10.6)],
        trace=[],
        floor=1.9,
        ceiling=19323.9,
    )


@dataclass
class DeadLetterReservationCoordinator:
    """Moves dead letter reservations through their life cycle and keeps a journal of what it did."""

    store: DeadLetterReservationStore
    validator: DeadLetterReservationValidator
    clock: Clock
    journal: list[str]
    engine: DeadLetterReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeadLetterReservationStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeadLetterReservationStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter reservation {code} not found")
        result = self.engine.price(item)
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


def new_dead_letter_reservation_coordinator(
    store: DeadLetterReservationStore,
    clock: Clock,
) -> DeadLetterReservationCoordinator:
    return DeadLetterReservationCoordinator(
        store=store,
        validator=default_dead_letter_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_dead_letter_reservation_engine(),
    )


def normalize_dead_letter_reservation_code(code: str) -> str:
    """Puts a dead letter reservation code in its canonical DLR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DLR-"):
        return clean
    return f"DLR-{clean.replace(' ', '-')}"


def merge_dead_letter_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def dead_letter_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def dead_letter_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 63445.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 63445.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_topic_plans_for_reservation(items: list[TopicPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_dead_letter_reservations_from_plan(items: list[TopicPlan]) -> list[DeadLetterReservation]:
    out: list[DeadLetterReservation] = []
    for item in items:
        derived = new_dead_letter_reservation(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def compute_dead_letter_reservation(item: DeadLetterReservation) -> str:
    return normalize_topic_plan_code(item.code)
