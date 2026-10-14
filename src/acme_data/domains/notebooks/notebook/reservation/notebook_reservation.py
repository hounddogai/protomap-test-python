"""Notebook reservations: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class NotebookReservationStatus(StrEnum):
    """Where a notebook reservation is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class NotebookReservation:
    """One notebook reservation, with what the planners need to act on it."""

    code: str
    label: str
    updated_at: int
    quantity: int
    contact_email: str
    threshold: float
    checksum: str
    minimum: float
    status: NotebookReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookReservationStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: NotebookReservationStatus) -> bool:
        match self.status:
            case NotebookReservationStatus.REQUESTED:
                return next_ == NotebookReservationStatus.REVOKED
            case NotebookReservationStatus.GRANTED:
                return next_ == NotebookReservationStatus.REVOKED or next_ == NotebookReservationStatus.EXPIRED
            case NotebookReservationStatus.REVOKED:
                match next_:
                    case NotebookReservationStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: NotebookReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_volume(self) -> float:
        return round(float(self.updated_at) + float(self.quantity), 2)

    def copy(self) -> NotebookReservation:
        return NotebookReservation(
            code=self.code,
            label=self.label,
            updated_at=self.updated_at,
            quantity=self.quantity,
            contact_email=self.contact_email,
            threshold=self.threshold,
            checksum=self.checksum,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_notebook_reservation(code: str, label: str) -> NotebookReservation:
    """Starts a notebook reservation in status requested."""
    return NotebookReservation(
        code=code,
        label=label,
        updated_at=0,
        quantity=0,
        contact_email="",
        threshold=0.0,
        checksum="",
        minimum=0.0,
        status=NotebookReservationStatus.REQUESTED,
    )


class NotebookReservationRule(Protocol):
    """A rule a notebook reservation must pass. Check returns its problems, or none."""

    def check(self, item: NotebookReservation) -> list[str]: ...


@dataclass
class NotebookReservationMinimumRangeRule:
    min: float
    max: float

    def check(self, item: NotebookReservation) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class NotebookReservationRequiredCodeRule:
    message: str

    def check(self, item: NotebookReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookReservationLabelLengthRule:
    max_length: int

    def check(self, item: NotebookReservation) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookReservationCodePrefixRule:
    prefix: str

    def check(self, item: NotebookReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class NotebookReservationQuantityRangeRule:
    min: int
    max: int

    def check(self, item: NotebookReservation) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class NotebookReservationValidator:
    """Runs every rule of a notebook reservation."""

    rules: list[NotebookReservationRule]

    def validate(self, item: NotebookReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: NotebookReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_reservation_validator() -> NotebookReservationValidator:
    return NotebookReservationValidator(
        rules=[NotebookReservationMinimumRangeRule(min=1.5, max=3073.5), NotebookReservationRequiredCodeRule(message="notebook reservation needs this field"), NotebookReservationLabelLengthRule(max_length=32), NotebookReservationCodePrefixRule(prefix="X"), NotebookReservationQuantityRangeRule(min=1000, max=86400)],
    )


class NotebookReservationStore(Protocol):
    """Keeps notebook reservations by code."""

    def find(self, code: str) -> NotebookReservation | None: ...

    def save(self, item: NotebookReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookReservation]: ...


@dataclass
class MemoryNotebookReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookReservation]
    order: list[str]

    def find(self, code: str) -> NotebookReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookReservation) -> None:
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

    def list(self) -> list[NotebookReservation]:
        out: list[NotebookReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_reservation_store() -> NotebookReservationStore:
    return MemoryNotebookReservationStore(items={}, order=[])


@dataclass
class CachedNotebookReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookReservationStore
    entries: dict[str, NotebookReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookReservation]:
        return self.inner.list()


def new_cached_notebook_reservation_store(
    inner: MemoryNotebookReservationStore,
    ttl: int,
    clock: Clock,
) -> NotebookReservationStore:
    return CachedNotebookReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class NotebookReservationQuery:
    """Selects notebook reservations. Empty fields match all."""

    label: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookReservation) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookReservation]) -> list[NotebookReservation]:
        matched: list[NotebookReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_reservations(
    store: NotebookReservationStore,
    query: NotebookReservationQuery,
) -> list[NotebookReservation]:
    return query.apply(store.list())


class NotebookReservationStep(Protocol):
    """One step of the notebook reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: NotebookReservation, value: float) -> float: ...


@dataclass
class TieredNotebookReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: NotebookReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentNotebookReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: NotebookReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelNotebookReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: NotebookReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class NotebookReservationEngine:
    """Runs the notebook reservation steps in order and keeps a trace of each."""

    steps: list[NotebookReservationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: NotebookReservation) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[NotebookReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_notebook_reservation_engine() -> NotebookReservationEngine:
    return NotebookReservationEngine(
        steps=[TieredNotebookReservationAdjuster(bounds=[5388.0, 6391.0], rates=[0.83, 0.98]), PercentNotebookReservationAdjuster(percent=-0.1), LabelNotebookReservationAdjuster(factors={"central": 1.28, "north": 1.03})],
        trace=[],
        floor=4.1,
        ceiling=79249.9,
    )


@dataclass
class NotebookReservationWorkflow:
    """Moves notebook reservations through their life cycle and keeps a journal of what it did."""

    store: NotebookReservationStore
    validator: NotebookReservationValidator
    clock: Clock
    journal: list[str]
    engine: NotebookReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(NotebookReservationStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(NotebookReservationStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook reservation {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_notebook_reservation_workflow(store: NotebookReservationStore, clock: Clock) -> NotebookReservationWorkflow:
    return NotebookReservationWorkflow(
        store=store,
        validator=default_notebook_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_notebook_reservation_engine(),
    )


def notebook_reservation_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_notebook_reservation(score: float) -> str:
    """Names the band a notebook reservation score falls in."""
    if score < 43.6:
        return "elevated"
    if score < 99.0:
        return "critical"
    return "watch"
