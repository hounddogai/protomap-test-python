"""Scheduled classification reservations: the record, its validation rules, stores, calculation, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class ScheduledClassificationReservationStatus(StrEnum):
    """Where a scheduled classification reservation is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledClassificationReservation:
    """The record of a scheduled classification reservation and its current status."""

    code: str
    name: str
    visible: bool
    score: float
    owner_team: str
    status: ScheduledClassificationReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledClassificationReservationStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledClassificationReservationStatus) -> bool:
        match self.status:
            case ScheduledClassificationReservationStatus.REQUESTED:
                match next_:
                    case ScheduledClassificationReservationStatus.GRANTED | ScheduledClassificationReservationStatus.EXPIRED:
                        return True
                return False
            case ScheduledClassificationReservationStatus.GRANTED:
                return next_ == ScheduledClassificationReservationStatus.EXPIRED
            case ScheduledClassificationReservationStatus.REVOKED:
                match next_:
                    case ScheduledClassificationReservationStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledClassificationReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled classification reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> ScheduledClassificationReservation:
        return ScheduledClassificationReservation(
            code=self.code,
            name=self.name,
            visible=self.visible,
            score=self.score,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_scheduled_classification_reservation(code: str, name: str) -> ScheduledClassificationReservation:
    """Starts a scheduled classification reservation in status requested."""
    return ScheduledClassificationReservation(
        code=code,
        name=name,
        visible=False,
        score=0.0,
        owner_team="",
        status=ScheduledClassificationReservationStatus.REQUESTED,
    )


class ScheduledClassificationReservationRule(Protocol):
    """A rule a scheduled classification reservation must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledClassificationReservation) -> list[str]: ...


@dataclass
class ScheduledClassificationReservationCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledClassificationReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledClassificationReservationOwnerTeamLengthRule:
    max_length: int

    def check(self, item: ScheduledClassificationReservation) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledClassificationReservationCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledClassificationReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledClassificationReservationRequiredCodeRule:
    message: str

    def check(self, item: ScheduledClassificationReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledClassificationReservationRequiredNameRule:
    message: str

    def check(self, item: ScheduledClassificationReservation) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledClassificationReservationValidator:
    """Runs every rule of a scheduled classification reservation."""

    rules: list[ScheduledClassificationReservationRule]

    def validate(self, item: ScheduledClassificationReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledClassificationReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledClassificationReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_classification_reservation_validator() -> ScheduledClassificationReservationValidator:
    return ScheduledClassificationReservationValidator(
        rules=[ScheduledClassificationReservationCodeLengthRule(max_length=1000), ScheduledClassificationReservationOwnerTeamLengthRule(max_length=32), ScheduledClassificationReservationCodePrefixRule(prefix="REF"), ScheduledClassificationReservationRequiredCodeRule(message="scheduled classification reservation needs a value"), ScheduledClassificationReservationRequiredNameRule(message="scheduled classification reservation needs a value")],
    )


class ScheduledClassificationReservationStore(Protocol):
    """Keeps scheduled classification reservations by code."""

    def find(self, code: str) -> ScheduledClassificationReservation | None: ...

    def save(self, item: ScheduledClassificationReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledClassificationReservation]: ...


@dataclass
class MemoryScheduledClassificationReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledClassificationReservation]
    order: list[str]

    def find(self, code: str) -> ScheduledClassificationReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledClassificationReservation) -> None:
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

    def list(self) -> list[ScheduledClassificationReservation]:
        out: list[ScheduledClassificationReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_classification_reservation_store() -> ScheduledClassificationReservationStore:
    return MemoryScheduledClassificationReservationStore(items={}, order=[])


@dataclass
class CachedScheduledClassificationReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledClassificationReservationStore
    entries: dict[str, ScheduledClassificationReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledClassificationReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledClassificationReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledClassificationReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledClassificationReservation]:
        return self.inner.list()


def new_cached_scheduled_classification_reservation_store(
    inner: MemoryScheduledClassificationReservationStore,
    ttl: int,
    clock: Clock,
) -> ScheduledClassificationReservationStore:
    return CachedScheduledClassificationReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledClassificationReservationQuery:
    """Selects scheduled classification reservations. Empty fields match all."""

    owner_team: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledClassificationReservation) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledClassificationReservation]) -> list[ScheduledClassificationReservation]:
        matched: list[ScheduledClassificationReservation] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_classification_reservations(
    store: ScheduledClassificationReservationStore,
    query: ScheduledClassificationReservationQuery,
) -> list[ScheduledClassificationReservation]:
    return query.apply(store.list())


class ScheduledClassificationReservationStep(Protocol):
    """One step of the scheduled classification reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledClassificationReservation, value: float) -> float: ...


@dataclass
class OwnerTeamScheduledClassificationReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: ScheduledClassificationReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedScheduledClassificationReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledClassificationReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledClassificationReservationScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: ScheduledClassificationReservation, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class RoundingScheduledClassificationReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledClassificationReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ScheduledClassificationReservationEngine:
    """Runs the scheduled classification reservation steps in order and keeps a trace of each."""

    steps: list[ScheduledClassificationReservationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledClassificationReservation) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledClassificationReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_classification_reservation_engine(
    flags: Registry,
) -> ScheduledClassificationReservationEngine:
    return ScheduledClassificationReservationEngine(
        steps=[OwnerTeamScheduledClassificationReservationAdjuster(factors={"west": 0.81, "central": 1.19}), FlaggedScheduledClassificationReservationAdjuster(flags=flags, flag="scheduled-classification-reservation-regional", percent=4.1), ScheduledClassificationReservationScoreOffsetAdjuster(weight=1.24), RoundingScheduledClassificationReservationAdjuster(step=0.5)],
        trace=[],
        floor=0.6,
        ceiling=27879.3,
    )


@dataclass
class ScheduledClassificationReservationCoordinator:
    """Moves scheduled classification reservations through their life cycle and keeps a journal of what it did."""

    store: ScheduledClassificationReservationStore
    validator: ScheduledClassificationReservationValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledClassificationReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled classification reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledClassificationReservationStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled classification reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledClassificationReservationStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled classification reservation {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_scheduled_classification_reservation_coordinator(
    store: ScheduledClassificationReservationStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledClassificationReservationCoordinator:
    return ScheduledClassificationReservationCoordinator(
        store=store,
        validator=default_scheduled_classification_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_classification_reservation_engine(flags),
    )


def classify_scheduled_classification_reservation(score: float) -> str:
    """Names the band a scheduled classification reservation score falls in."""
    if score < 19.4:
        return "ok"
    if score < 23.2:
        return "minimal"
    if score < 36.0:
        return "watch"
    return "critical"


def merge_scheduled_classification_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_classification_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.17
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def scheduled_classification_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400
