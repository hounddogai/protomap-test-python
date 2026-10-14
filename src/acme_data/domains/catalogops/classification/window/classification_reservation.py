"""Classification reservations: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.steward.segment.manual_steward_entry import ManualStewardEntry
from acme_data.domains.catalogops.steward.segment.steward_segment import steward_segment_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ClassificationReservationStatus(StrEnum):
    """Where a classification reservation is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ClassificationReservation:
    """A classification reservation. Its code is unique within a tenant."""

    code: str
    label: str
    batch_size: int
    locale: str
    visible: bool
    status: ClassificationReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationReservationStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ClassificationReservationStatus) -> bool:
        match self.status:
            case ClassificationReservationStatus.IDLE:
                return next_ == ClassificationReservationStatus.WARMING or next_ == ClassificationReservationStatus.STOPPED
            case ClassificationReservationStatus.WARMING:
                return next_ == ClassificationReservationStatus.STOPPED
            case ClassificationReservationStatus.READY:
                match next_:
                    case ClassificationReservationStatus.STOPPED:
                        return True
                return False
            case ClassificationReservationStatus.DRAINING:
                return next_ == ClassificationReservationStatus.STOPPED
        return False

    def move_to(self, next_: ClassificationReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'classification reservation'} {self.code}"

    def measured_value(self) -> float:
        return float(self.batch_size)

    def copy(self) -> ClassificationReservation:
        return ClassificationReservation(
            code=self.code,
            label=self.label,
            batch_size=self.batch_size,
            locale=self.locale,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_classification_reservation(code: str, label: str) -> ClassificationReservation:
    """Starts a classification reservation in status idle."""
    return ClassificationReservation(
        code=code,
        label=label,
        batch_size=0,
        locale="",
        visible=False,
        status=ClassificationReservationStatus.IDLE,
    )


class ClassificationReservationRule(Protocol):
    """A rule a classification reservation must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationReservation) -> list[str]: ...


@dataclass
class ClassificationReservationBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: ClassificationReservation) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ClassificationReservationCodePrefixRule:
    prefix: str

    def check(self, item: ClassificationReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ClassificationReservationRequiredLocaleRule:
    message: str

    def check(self, item: ClassificationReservation) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationReservationCodeLengthRule:
    max_length: int

    def check(self, item: ClassificationReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationReservationAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: ClassificationReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is stale"]
        return []


@dataclass
class ClassificationReservationValidator:
    """Runs every rule of a classification reservation."""

    rules: list[ClassificationReservationRule]

    def validate(self, item: ClassificationReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ClassificationReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_reservation_validator() -> ClassificationReservationValidator:
    return ClassificationReservationValidator(
        rules=[ClassificationReservationBatchSizeRangeRule(min=32, max=120), ClassificationReservationCodePrefixRule(prefix="ACM"), ClassificationReservationRequiredLocaleRule(message="classification reservation needs this field"), ClassificationReservationCodeLengthRule(max_length=86400), ClassificationReservationAllowedLocaleRule(allowed=["global"])],
    )


class ClassificationReservationStore(Protocol):
    """Keeps classification reservations by code."""

    def find(self, code: str) -> ClassificationReservation | None: ...

    def save(self, item: ClassificationReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ClassificationReservation]: ...


@dataclass
class MemoryClassificationReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ClassificationReservation]
    order: list[str]

    def find(self, code: str) -> ClassificationReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ClassificationReservation) -> None:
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

    def list(self) -> list[ClassificationReservation]:
        out: list[ClassificationReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_classification_reservation_store() -> ClassificationReservationStore:
    return MemoryClassificationReservationStore(items={}, order=[])


@dataclass
class CachedClassificationReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryClassificationReservationStore
    entries: dict[str, ClassificationReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ClassificationReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ClassificationReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ClassificationReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ClassificationReservation]:
        return self.inner.list()


def new_cached_classification_reservation_store(
    inner: MemoryClassificationReservationStore,
    ttl: int,
    clock: Clock,
) -> ClassificationReservationStore:
    return CachedClassificationReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ClassificationReservationQuery:
    """Selects classification reservations. Empty fields match all."""

    locale: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: ClassificationReservation) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ClassificationReservation]) -> list[ClassificationReservation]:
        matched: list[ClassificationReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_classification_reservations(
    store: ClassificationReservationStore,
    query: ClassificationReservationQuery,
) -> list[ClassificationReservation]:
    return query.apply(store.list())


class ClassificationReservationAdjuster(Protocol):
    """One step of the classification reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ClassificationReservation, value: float) -> float: ...


@dataclass
class CapClassificationReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ClassificationReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumClassificationReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ClassificationReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ClassificationReservationBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: ClassificationReservation, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class ClassificationReservationEngine:
    """Runs the classification reservation steps in order and keeps a trace of each."""

    steps: list[ClassificationReservationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ClassificationReservation) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ClassificationReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_classification_reservation_engine() -> ClassificationReservationEngine:
    return ClassificationReservationEngine(
        steps=[CapClassificationReservationAdjuster(cap=39598.0), MinimumClassificationReservationAdjuster(minimum=47.9), ClassificationReservationBatchSizeOffsetAdjuster(weight=0.6)],
        trace=[],
        floor=2.9,
        ceiling=4711.6,
    )


@dataclass
class ClassificationReservationWorkflow:
    """Moves classification reservations through their life cycle and keeps a journal of what it did."""

    store: ClassificationReservationStore
    validator: ClassificationReservationValidator
    clock: Clock
    journal: list[str]
    engine: ClassificationReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(ClassificationReservationStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ClassificationReservationStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification reservation {code} not found")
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


def new_classification_reservation_workflow(
    store: ClassificationReservationStore,
    clock: Clock,
) -> ClassificationReservationWorkflow:
    return ClassificationReservationWorkflow(
        store=store,
        validator=default_classification_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_classification_reservation_engine(),
    )


def probe_classification_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("classification-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_classification_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classification_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.88
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_manual_steward_entries_for_reservation(items: list[ManualStewardEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_classification_reservations_from_entry(
    items: list[ManualStewardEntry],
) -> list[ClassificationReservation]:
    out: list[ClassificationReservation] = []
    for item in items:
        derived = new_classification_reservation(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def reconcile_classification_reservation(item: ClassificationReservation) -> str:
    return steward_segment_bucket(item.measured_value())
