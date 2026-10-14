"""Manual dead letter reservations: the record, its validation rules, stores, calculation, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class ManualDeadLetterReservationStatus(StrEnum):
    """Where a manual dead letter reservation is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ManualDeadLetterReservation:
    """One manual dead letter reservation, with what the planners need to act on it."""

    code: str
    label: str
    freshness_hours: int
    attributes: dict[str, str]
    visible: bool
    rate: float
    status: ManualDeadLetterReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualDeadLetterReservationStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ManualDeadLetterReservationStatus) -> bool:
        match self.status:
            case ManualDeadLetterReservationStatus.IDLE:
                return next_ == ManualDeadLetterReservationStatus.DRAINING
            case ManualDeadLetterReservationStatus.WARMING:
                match next_:
                    case ManualDeadLetterReservationStatus.READY:
                        return True
                return False
            case ManualDeadLetterReservationStatus.READY:
                match next_:
                    case ManualDeadLetterReservationStatus.DRAINING | ManualDeadLetterReservationStatus.STOPPED:
                        return True
                return False
            case ManualDeadLetterReservationStatus.DRAINING:
                match next_:
                    case ManualDeadLetterReservationStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualDeadLetterReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual dead letter reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_value(self) -> float:
        return round(float(self.freshness_hours) * self.rate, 2)

    def copy(self) -> ManualDeadLetterReservation:
        return ManualDeadLetterReservation(
            code=self.code,
            label=self.label,
            freshness_hours=self.freshness_hours,
            attributes=self.attributes,
            visible=self.visible,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_dead_letter_reservation(code: str, label: str) -> ManualDeadLetterReservation:
    """Starts a manual dead letter reservation in status idle."""
    return ManualDeadLetterReservation(
        code=code,
        label=label,
        freshness_hours=0,
        attributes={},
        visible=False,
        rate=0.0,
        status=ManualDeadLetterReservationStatus.IDLE,
    )


class ManualDeadLetterReservationRule(Protocol):
    """A rule a manual dead letter reservation must pass. Check returns its problems, or none."""

    def check(self, item: ManualDeadLetterReservation) -> list[str]: ...


@dataclass
class ManualDeadLetterReservationCodeLengthRule:
    max_length: int

    def check(self, item: ManualDeadLetterReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualDeadLetterReservationRateRangeRule:
    min: float
    max: float

    def check(self, item: ManualDeadLetterReservation) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class ManualDeadLetterReservationFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: ManualDeadLetterReservation) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualDeadLetterReservationValidator:
    """Runs every rule of a manual dead letter reservation."""

    rules: list[ManualDeadLetterReservationRule]

    def validate(self, item: ManualDeadLetterReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualDeadLetterReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualDeadLetterReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_dead_letter_reservation_validator() -> ManualDeadLetterReservationValidator:
    return ManualDeadLetterReservationValidator(
        rules=[ManualDeadLetterReservationCodeLengthRule(max_length=16), ManualDeadLetterReservationRateRangeRule(min=7.9, max=297.2), ManualDeadLetterReservationFreshnessHoursRangeRule(min=16, max=120)],
    )


class ManualDeadLetterReservationStore(Protocol):
    """Keeps manual dead letter reservations by code."""

    def find(self, code: str) -> ManualDeadLetterReservation | None: ...

    def save(self, item: ManualDeadLetterReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualDeadLetterReservation]: ...


@dataclass
class MemoryManualDeadLetterReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualDeadLetterReservation]
    order: list[str]

    def find(self, code: str) -> ManualDeadLetterReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualDeadLetterReservation) -> None:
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

    def list(self) -> list[ManualDeadLetterReservation]:
        out: list[ManualDeadLetterReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_dead_letter_reservation_store() -> ManualDeadLetterReservationStore:
    return MemoryManualDeadLetterReservationStore(items={}, order=[])


@dataclass
class CachedManualDeadLetterReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualDeadLetterReservationStore
    entries: dict[str, ManualDeadLetterReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualDeadLetterReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualDeadLetterReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualDeadLetterReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualDeadLetterReservation]:
        return self.inner.list()


def new_cached_manual_dead_letter_reservation_store(
    inner: MemoryManualDeadLetterReservationStore,
    ttl: int,
    clock: Clock,
) -> ManualDeadLetterReservationStore:
    return CachedManualDeadLetterReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualDeadLetterReservationQuery:
    """Selects manual dead letter reservations. Empty fields match all."""

    label: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualDeadLetterReservation) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualDeadLetterReservation]) -> list[ManualDeadLetterReservation]:
        matched: list[ManualDeadLetterReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_dead_letter_reservations(
    store: ManualDeadLetterReservationStore,
    query: ManualDeadLetterReservationQuery,
) -> list[ManualDeadLetterReservation]:
    return query.apply(store.list())


class ManualDeadLetterReservationFactor(Protocol):
    """One step of the manual dead letter reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualDeadLetterReservation, value: float) -> float: ...


@dataclass
class FlaggedManualDeadLetterReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualDeadLetterReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingManualDeadLetterReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualDeadLetterReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualDeadLetterReservationFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: ManualDeadLetterReservation, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class PercentManualDeadLetterReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualDeadLetterReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapManualDeadLetterReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualDeadLetterReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ManualDeadLetterReservationEngine:
    """Runs the manual dead letter reservation steps in order and keeps a trace of each."""

    steps: list[ManualDeadLetterReservationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualDeadLetterReservation) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualDeadLetterReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_dead_letter_reservation_engine(flags: Registry) -> ManualDeadLetterReservationEngine:
    return ManualDeadLetterReservationEngine(
        steps=[FlaggedManualDeadLetterReservationAdjuster(flags=flags, flag="manual-dead-letter-reservation-tiered", percent=9.7), RoundingManualDeadLetterReservationAdjuster(step=0.05), ManualDeadLetterReservationFreshnessHoursOffsetAdjuster(weight=0.72), PercentManualDeadLetterReservationAdjuster(percent=-12.1), CapManualDeadLetterReservationAdjuster(cap=17175.0)],
        trace=[],
        floor=2.8,
        ceiling=12523.5,
    )


@dataclass
class ManualDeadLetterReservationManager:
    """Moves manual dead letter reservations through their life cycle and keeps a journal of what it did."""

    store: ManualDeadLetterReservationStore
    validator: ManualDeadLetterReservationValidator
    clock: Clock
    journal: list[str]
    engine: ManualDeadLetterReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual dead letter reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualDeadLetterReservationStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual dead letter reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualDeadLetterReservationStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual dead letter reservation {code} not found")
        result = self.engine.run(item)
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


def new_manual_dead_letter_reservation_manager(
    store: ManualDeadLetterReservationStore,
    clock: Clock,
    flags: Registry,
) -> ManualDeadLetterReservationManager:
    return ManualDeadLetterReservationManager(
        store=store,
        validator=default_manual_dead_letter_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_dead_letter_reservation_engine(flags),
    )


def manual_dead_letter_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def classify_manual_dead_letter_reservation(score: float) -> str:
    """Names the band a manual dead letter reservation score falls in."""
    if score < 77.1:
        return "ok"
    if score < 95.5:
        return "watch"
    return "high"


def merge_manual_dead_letter_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_dead_letter_reservation_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
