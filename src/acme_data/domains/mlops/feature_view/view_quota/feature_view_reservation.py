"""Feature view reservations: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class FeatureViewReservationStatus(StrEnum):
    """Where a feature view reservation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FeatureViewReservation:
    """One feature view reservation, with what the planners need to act on it."""

    code: str
    name: str
    phone: str
    version: int
    unit: str
    discount: float
    title: str
    status: FeatureViewReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewReservationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewReservationStatus) -> bool:
        match self.status:
            case FeatureViewReservationStatus.PLANNED:
                match next_:
                    case FeatureViewReservationStatus.COMPLETED:
                        return True
                return False
            case FeatureViewReservationStatus.SCHEDULED:
                match next_:
                    case FeatureViewReservationStatus.IN_PROGRESS:
                        return True
                return False
            case FeatureViewReservationStatus.IN_PROGRESS:
                match next_:
                    case FeatureViewReservationStatus.COMPLETED:
                        return True
                return False
            case FeatureViewReservationStatus.COMPLETED:
                return next_ == FeatureViewReservationStatus.CANCELLED
        return False

    def move_to(self, next_: FeatureViewReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_exposure(self) -> float:
        return round(self.discount * float(self.version), 2)

    def copy(self) -> FeatureViewReservation:
        return FeatureViewReservation(
            code=self.code,
            name=self.name,
            phone=self.phone,
            version=self.version,
            unit=self.unit,
            discount=self.discount,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_feature_view_reservation(code: str, name: str) -> FeatureViewReservation:
    """Starts a feature view reservation in status planned."""
    return FeatureViewReservation(
        code=code,
        name=name,
        phone="",
        version=0,
        unit="",
        discount=0.0,
        title="",
        status=FeatureViewReservationStatus.PLANNED,
    )


class FeatureViewReservationRule(Protocol):
    """A rule a feature view reservation must pass. Check returns its problems, or none."""

    def check(self, item: FeatureViewReservation) -> list[str]: ...


@dataclass
class FeatureViewReservationCodePrefixRule:
    prefix: str

    def check(self, item: FeatureViewReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FeatureViewReservationRequiredUnitRule:
    message: str

    def check(self, item: FeatureViewReservation) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewReservationUnitLengthRule:
    max_length: int

    def check(self, item: FeatureViewReservation) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewReservationDiscountRangeRule:
    min: float
    max: float

    def check(self, item: FeatureViewReservation) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FeatureViewReservationValidator:
    """Runs every rule of a feature view reservation."""

    rules: list[FeatureViewReservationRule]

    def validate(self, item: FeatureViewReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FeatureViewReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FeatureViewReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_feature_view_reservation_validator() -> FeatureViewReservationValidator:
    return FeatureViewReservationValidator(
        rules=[FeatureViewReservationCodePrefixRule(prefix="REF"), FeatureViewReservationRequiredUnitRule(message="feature view reservation needs a value"), FeatureViewReservationUnitLengthRule(max_length=3600), FeatureViewReservationDiscountRangeRule(min=0.5, max=3094.1)],
    )


class FeatureViewReservationStore(Protocol):
    """Keeps feature view reservations by code."""

    def find(self, code: str) -> FeatureViewReservation | None: ...

    def save(self, item: FeatureViewReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FeatureViewReservation]: ...


@dataclass
class MemoryFeatureViewReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FeatureViewReservation]
    order: list[str]

    def find(self, code: str) -> FeatureViewReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FeatureViewReservation) -> None:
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

    def list(self) -> list[FeatureViewReservation]:
        out: list[FeatureViewReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_feature_view_reservation_store() -> FeatureViewReservationStore:
    return MemoryFeatureViewReservationStore(items={}, order=[])


@dataclass
class CachedFeatureViewReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFeatureViewReservationStore
    entries: dict[str, FeatureViewReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FeatureViewReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FeatureViewReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FeatureViewReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FeatureViewReservation]:
        return self.inner.list()


def new_cached_feature_view_reservation_store(
    inner: MemoryFeatureViewReservationStore,
    ttl: int,
    clock: Clock,
) -> FeatureViewReservationStore:
    return CachedFeatureViewReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FeatureViewReservationQuery:
    """Selects feature view reservations. Empty fields match all."""

    unit: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: FeatureViewReservation) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FeatureViewReservation]) -> list[FeatureViewReservation]:
        matched: list[FeatureViewReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_feature_view_reservations(
    store: FeatureViewReservationStore,
    query: FeatureViewReservationQuery,
) -> list[FeatureViewReservation]:
    return query.apply(store.list())


class FeatureViewReservationModifier(Protocol):
    """One step of the feature view reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FeatureViewReservation, value: float) -> float: ...


@dataclass
class FeatureViewReservationDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: FeatureViewReservation, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class FlaggedFeatureViewReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FeatureViewReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentFeatureViewReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FeatureViewReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FeatureViewReservationEngine:
    """Runs the feature view reservation steps in order and keeps a trace of each."""

    steps: list[FeatureViewReservationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FeatureViewReservation) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FeatureViewReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_feature_view_reservation_engine(flags: Registry) -> FeatureViewReservationEngine:
    return FeatureViewReservationEngine(
        steps=[FeatureViewReservationDiscountOffsetAdjuster(weight=1.3), FlaggedFeatureViewReservationAdjuster(flags=flags, flag="feature-view-reservation-manual", percent=-4.0), PercentFeatureViewReservationAdjuster(percent=15.5)],
        trace=[],
        floor=4.2,
        ceiling=54173.0,
    )


@dataclass
class FeatureViewReservationCoordinator:
    """Moves feature view reservations through their life cycle and keeps a journal of what it did."""

    store: FeatureViewReservationStore
    validator: FeatureViewReservationValidator
    clock: Clock
    journal: list[str]
    engine: FeatureViewReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(FeatureViewReservationStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FeatureViewReservationStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view reservation {code} not found")
        result = self.engine.evaluate(item)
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


def new_feature_view_reservation_coordinator(
    store: FeatureViewReservationStore,
    clock: Clock,
    flags: Registry,
) -> FeatureViewReservationCoordinator:
    return FeatureViewReservationCoordinator(
        store=store,
        validator=default_feature_view_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_feature_view_reservation_engine(flags),
    )


def normalize_feature_view_reservation_code(code: str) -> str:
    """Puts a feature view reservation code in its canonical FVR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FVR-"):
        return clean
    return f"FVR-{clean.replace(' ', '-')}"


def merge_feature_view_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
