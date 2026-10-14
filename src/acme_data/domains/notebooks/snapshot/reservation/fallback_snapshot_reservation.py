"""Fallback snapshot reservations: the record, its validation rules, stores, calculation, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.assignment.export_target import ExportTarget, export_target_bucket
from acme_data.domains.notebooks.schedule.proposal.schedule_proposal import (
    ScheduleProposal,
    schedule_proposal_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class FallbackSnapshotReservationStatus(StrEnum):
    """Where a fallback snapshot reservation is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FallbackSnapshotReservation:
    """The record of a fallback snapshot reservation and its current status."""

    code: str
    label: str
    watermark: int
    feature_name: str
    timezone: str
    source: str
    notes: str
    status: FallbackSnapshotReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackSnapshotReservationStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackSnapshotReservationStatus) -> bool:
        match self.status:
            case FallbackSnapshotReservationStatus.REQUESTED:
                return next_ == FallbackSnapshotReservationStatus.REVOKED
            case FallbackSnapshotReservationStatus.GRANTED:
                return next_ == FallbackSnapshotReservationStatus.REVOKED or next_ == FallbackSnapshotReservationStatus.EXPIRED
            case FallbackSnapshotReservationStatus.REVOKED:
                return next_ == FallbackSnapshotReservationStatus.EXPIRED
        return False

    def move_to(self, next_: FallbackSnapshotReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback snapshot reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return float(self.watermark)

    def copy(self) -> FallbackSnapshotReservation:
        return FallbackSnapshotReservation(
            code=self.code,
            label=self.label,
            watermark=self.watermark,
            feature_name=self.feature_name,
            timezone=self.timezone,
            source=self.source,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_fallback_snapshot_reservation(code: str, label: str) -> FallbackSnapshotReservation:
    """Starts a fallback snapshot reservation in status requested."""
    return FallbackSnapshotReservation(
        code=code,
        label=label,
        watermark=0,
        feature_name="",
        timezone="",
        source="",
        notes="",
        status=FallbackSnapshotReservationStatus.REQUESTED,
    )


class FallbackSnapshotReservationRule(Protocol):
    """A rule a fallback snapshot reservation must pass. Check returns its problems, or none."""

    def check(self, item: FallbackSnapshotReservation) -> list[str]: ...


@dataclass
class FallbackSnapshotReservationRequiredCodeRule:
    message: str

    def check(self, item: FallbackSnapshotReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackSnapshotReservationFeatureNameLengthRule:
    max_length: int

    def check(self, item: FallbackSnapshotReservation) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackSnapshotReservationRequiredFeatureNameRule:
    message: str

    def check(self, item: FallbackSnapshotReservation) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackSnapshotReservationWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: FallbackSnapshotReservation) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class FallbackSnapshotReservationCodeLengthRule:
    max_length: int

    def check(self, item: FallbackSnapshotReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackSnapshotReservationLabelLengthRule:
    max_length: int

    def check(self, item: FallbackSnapshotReservation) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackSnapshotReservationValidator:
    """Runs every rule of a fallback snapshot reservation."""

    rules: list[FallbackSnapshotReservationRule]

    def validate(self, item: FallbackSnapshotReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackSnapshotReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackSnapshotReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_snapshot_reservation_validator() -> FallbackSnapshotReservationValidator:
    return FallbackSnapshotReservationValidator(
        rules=[FallbackSnapshotReservationRequiredCodeRule(message="fallback snapshot reservation needs this field"), FallbackSnapshotReservationFeatureNameLengthRule(max_length=3600), FallbackSnapshotReservationRequiredFeatureNameRule(message="fallback snapshot reservation needs an entry"), FallbackSnapshotReservationWatermarkRangeRule(min=32, max=120), FallbackSnapshotReservationCodeLengthRule(max_length=32), FallbackSnapshotReservationLabelLengthRule(max_length=86400)],
    )


class FallbackSnapshotReservationStore(Protocol):
    """Keeps fallback snapshot reservations by code."""

    def find(self, code: str) -> FallbackSnapshotReservation | None: ...

    def save(self, item: FallbackSnapshotReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackSnapshotReservation]: ...


@dataclass
class MemoryFallbackSnapshotReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackSnapshotReservation]
    order: list[str]

    def find(self, code: str) -> FallbackSnapshotReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackSnapshotReservation) -> None:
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

    def list(self) -> list[FallbackSnapshotReservation]:
        out: list[FallbackSnapshotReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_snapshot_reservation_store() -> FallbackSnapshotReservationStore:
    return MemoryFallbackSnapshotReservationStore(items={}, order=[])


@dataclass
class CachedFallbackSnapshotReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackSnapshotReservationStore
    entries: dict[str, FallbackSnapshotReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackSnapshotReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackSnapshotReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackSnapshotReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackSnapshotReservation]:
        return self.inner.list()


def new_cached_fallback_snapshot_reservation_store(
    inner: MemoryFallbackSnapshotReservationStore,
    ttl: int,
    clock: Clock,
) -> FallbackSnapshotReservationStore:
    return CachedFallbackSnapshotReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackSnapshotReservationQuery:
    """Selects fallback snapshot reservations. Empty fields match all."""

    source: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackSnapshotReservation) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackSnapshotReservation]) -> list[FallbackSnapshotReservation]:
        matched: list[FallbackSnapshotReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_snapshot_reservations(
    store: FallbackSnapshotReservationStore,
    query: FallbackSnapshotReservationQuery,
) -> list[FallbackSnapshotReservation]:
    return query.apply(store.list())


class FallbackSnapshotReservationFactor(Protocol):
    """One step of the fallback snapshot reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackSnapshotReservation, value: float) -> float: ...


@dataclass
class TieredFallbackSnapshotReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackSnapshotReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumFallbackSnapshotReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackSnapshotReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapFallbackSnapshotReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackSnapshotReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentFallbackSnapshotReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackSnapshotReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingFallbackSnapshotReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackSnapshotReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FallbackSnapshotReservationEngine:
    """Runs the fallback snapshot reservation steps in order and keeps a trace of each."""

    steps: list[FallbackSnapshotReservationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FallbackSnapshotReservation) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackSnapshotReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_fallback_snapshot_reservation_engine() -> FallbackSnapshotReservationEngine:
    return FallbackSnapshotReservationEngine(
        steps=[TieredFallbackSnapshotReservationAdjuster(bounds=[1898.0, 8308.0], rates=[0.82, 0.87]), MinimumFallbackSnapshotReservationAdjuster(minimum=17.8), CapFallbackSnapshotReservationAdjuster(cap=44823.0), PercentFallbackSnapshotReservationAdjuster(percent=6.8), RoundingFallbackSnapshotReservationAdjuster(step=0.05)],
        trace=[],
        floor=2.9,
        ceiling=22748.0,
    )


@dataclass
class FallbackSnapshotReservationService:
    """Moves fallback snapshot reservations through their life cycle and keeps a journal of what it did."""

    store: FallbackSnapshotReservationStore
    validator: FallbackSnapshotReservationValidator
    clock: Clock
    journal: list[str]
    engine: FallbackSnapshotReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback snapshot reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackSnapshotReservationStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback snapshot reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackSnapshotReservationStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback snapshot reservation {code} not found")
        result = self.engine.evaluate(item)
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


def new_fallback_snapshot_reservation_service(
    store: FallbackSnapshotReservationStore,
    clock: Clock,
) -> FallbackSnapshotReservationService:
    return FallbackSnapshotReservationService(
        store=store,
        validator=default_fallback_snapshot_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_snapshot_reservation_engine(),
    )


def normalize_fallback_snapshot_reservation_code(code: str) -> str:
    """Puts a fallback snapshot reservation code in its canonical FSR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FSR-"):
        return clean
    return f"FSR-{clean.replace(' ', '-')}"


def fallback_snapshot_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 1695.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 1695.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_schedule_proposals_for_reservation(items: list[ScheduleProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_fallback_snapshot_reservations_from_proposal(
    items: list[ScheduleProposal],
) -> list[FallbackSnapshotReservation]:
    out: list[FallbackSnapshotReservation] = []
    for item in items:
        derived = new_fallback_snapshot_reservation(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def balance_fallback_snapshot_reservation(item: FallbackSnapshotReservation) -> float:
    return schedule_proposal_weight(7, True)


def summarize_export_targets_for_reservation(items: list[ExportTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_fallback_snapshot_reservations_from_target(
    items: list[ExportTarget],
) -> list[FallbackSnapshotReservation]:
    out: list[FallbackSnapshotReservation] = []
    for item in items:
        derived = new_fallback_snapshot_reservation(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def derive_fallback_snapshot_reservation(item: FallbackSnapshotReservation) -> str:
    return export_target_bucket(item.measured_value())
