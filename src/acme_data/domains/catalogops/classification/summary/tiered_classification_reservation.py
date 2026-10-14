"""Tiered classification reservations: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class TieredClassificationReservationStatus(StrEnum):
    """Where a tiered classification reservation is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TieredClassificationReservation:
    """A tiered classification reservation as the classification team keeps it."""

    code: str
    label: str
    ratio: float
    duration_minutes: int
    row_count: int
    cost: float
    notes: str
    discount: float
    freshness_hours: int
    status: TieredClassificationReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredClassificationReservationStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TieredClassificationReservationStatus) -> bool:
        match self.status:
            case TieredClassificationReservationStatus.PROPOSED:
                match next_:
                    case TieredClassificationReservationStatus.REJECTED:
                        return True
                return False
            case TieredClassificationReservationStatus.APPROVED:
                match next_:
                    case TieredClassificationReservationStatus.REJECTED | TieredClassificationReservationStatus.WITHDRAWN:
                        return True
                return False
            case TieredClassificationReservationStatus.REJECTED:
                return next_ == TieredClassificationReservationStatus.WITHDRAWN
        return False

    def move_to(self, next_: TieredClassificationReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered classification reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_volume(self) -> float:
        return round(float(self.freshness_hours) - self.cost, 2)

    def copy(self) -> TieredClassificationReservation:
        return TieredClassificationReservation(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            duration_minutes=self.duration_minutes,
            row_count=self.row_count,
            cost=self.cost,
            notes=self.notes,
            discount=self.discount,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tiered_classification_reservation(code: str, label: str) -> TieredClassificationReservation:
    """Starts a tiered classification reservation in status proposed."""
    return TieredClassificationReservation(
        code=code,
        label=label,
        ratio=0.0,
        duration_minutes=0,
        row_count=0,
        cost=0.0,
        notes="",
        discount=0.0,
        freshness_hours=0,
        status=TieredClassificationReservationStatus.PROPOSED,
    )


class TieredClassificationReservationRule(Protocol):
    """A rule a tiered classification reservation must pass. Check returns its problems, or none."""

    def check(self, item: TieredClassificationReservation) -> list[str]: ...


@dataclass
class TieredClassificationReservationNotesLengthRule:
    max_length: int

    def check(self, item: TieredClassificationReservation) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredClassificationReservationLabelLengthRule:
    max_length: int

    def check(self, item: TieredClassificationReservation) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredClassificationReservationRequiredLabelRule:
    message: str

    def check(self, item: TieredClassificationReservation) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredClassificationReservationCodeLengthRule:
    max_length: int

    def check(self, item: TieredClassificationReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredClassificationReservationRatioRangeRule:
    min: float
    max: float

    def check(self, item: TieredClassificationReservation) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredClassificationReservationAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TieredClassificationReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class TieredClassificationReservationValidator:
    """Runs every rule of a tiered classification reservation."""

    rules: list[TieredClassificationReservationRule]

    def validate(self, item: TieredClassificationReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredClassificationReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredClassificationReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_classification_reservation_validator() -> TieredClassificationReservationValidator:
    return TieredClassificationReservationValidator(
        rules=[TieredClassificationReservationNotesLengthRule(max_length=16), TieredClassificationReservationLabelLengthRule(max_length=80), TieredClassificationReservationRequiredLabelRule(message="tiered classification reservation needs a value"), TieredClassificationReservationCodeLengthRule(max_length=120), TieredClassificationReservationRatioRangeRule(min=8.9, max=1343.1), TieredClassificationReservationAllowedCodeRule(allowed=["primary", "global", "seasonal"])],
    )


class TieredClassificationReservationStore(Protocol):
    """Keeps tiered classification reservations by code."""

    def find(self, code: str) -> TieredClassificationReservation | None: ...

    def save(self, item: TieredClassificationReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredClassificationReservation]: ...


@dataclass
class MemoryTieredClassificationReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredClassificationReservation]
    order: list[str]

    def find(self, code: str) -> TieredClassificationReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredClassificationReservation) -> None:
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

    def list(self) -> list[TieredClassificationReservation]:
        out: list[TieredClassificationReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_classification_reservation_store() -> TieredClassificationReservationStore:
    return MemoryTieredClassificationReservationStore(items={}, order=[])


@dataclass
class CachedTieredClassificationReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredClassificationReservationStore
    entries: dict[str, TieredClassificationReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredClassificationReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredClassificationReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredClassificationReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredClassificationReservation]:
        return self.inner.list()


def new_cached_tiered_classification_reservation_store(
    inner: MemoryTieredClassificationReservationStore,
    ttl: int,
    clock: Clock,
) -> TieredClassificationReservationStore:
    return CachedTieredClassificationReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredClassificationReservationQuery:
    """Selects tiered classification reservations. Empty fields match all."""

    label: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredClassificationReservation) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredClassificationReservation]) -> list[TieredClassificationReservation]:
        matched: list[TieredClassificationReservation] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_classification_reservations(
    store: TieredClassificationReservationStore,
    query: TieredClassificationReservationQuery,
) -> list[TieredClassificationReservation]:
    return query.apply(store.list())


class TieredClassificationReservationAdjuster(Protocol):
    """One step of the tiered classification reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredClassificationReservation, value: float) -> float: ...


@dataclass
class MinimumTieredClassificationReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredClassificationReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredClassificationReservationDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: TieredClassificationReservation, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class CapTieredClassificationReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredClassificationReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredClassificationReservationEngine:
    """Runs the tiered classification reservation steps in order and keeps a trace of each."""

    steps: list[TieredClassificationReservationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredClassificationReservation) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredClassificationReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_classification_reservation_engine() -> TieredClassificationReservationEngine:
    return TieredClassificationReservationEngine(
        steps=[MinimumTieredClassificationReservationAdjuster(minimum=31.7), TieredClassificationReservationDurationMinutesOffsetAdjuster(weight=0.37), CapTieredClassificationReservationAdjuster(cap=14128.0)],
        trace=[],
        floor=2.7,
        ceiling=98631.1,
    )


def classify_tiered_classification_reservation(score: float) -> str:
    """Names the band a tiered classification reservation score falls in."""
    if score < 49.1:
        return "medium"
    if score < 67.2:
        return "high"
    return "minimal"


def merge_tiered_classification_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
