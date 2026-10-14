"""Primary guardrail reservations: the record, its validation rules, stores, calculation, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.review.experiment_batch import ExperimentBatch
from acme_data.domains.experimentation.experiment.review.experiment_record import experiment_record_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class PrimaryGuardrailReservationStatus(StrEnum):
    """Where a primary guardrail reservation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PrimaryGuardrailReservation:
    """A primary guardrail reservation as the guardrail team keeps it."""

    code: str
    name: str
    external_ref: str
    checksum: str
    updated_at: int
    approved: bool
    floor_value: float
    status: PrimaryGuardrailReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryGuardrailReservationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PrimaryGuardrailReservationStatus) -> bool:
        match self.status:
            case PrimaryGuardrailReservationStatus.PLANNED:
                match next_:
                    case PrimaryGuardrailReservationStatus.CANCELLED:
                        return True
                return False
            case PrimaryGuardrailReservationStatus.SCHEDULED:
                return next_ == PrimaryGuardrailReservationStatus.IN_PROGRESS or next_ == PrimaryGuardrailReservationStatus.COMPLETED
            case PrimaryGuardrailReservationStatus.IN_PROGRESS:
                match next_:
                    case PrimaryGuardrailReservationStatus.COMPLETED | PrimaryGuardrailReservationStatus.CANCELLED:
                        return True
                return False
            case PrimaryGuardrailReservationStatus.COMPLETED:
                return next_ == PrimaryGuardrailReservationStatus.CANCELLED
        return False

    def move_to(self, next_: PrimaryGuardrailReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary guardrail reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_total(self) -> float:
        return round(self.floor_value * float(self.updated_at), 2)

    def copy(self) -> PrimaryGuardrailReservation:
        return PrimaryGuardrailReservation(
            code=self.code,
            name=self.name,
            external_ref=self.external_ref,
            checksum=self.checksum,
            updated_at=self.updated_at,
            approved=self.approved,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_guardrail_reservation(code: str, name: str) -> PrimaryGuardrailReservation:
    """Starts a primary guardrail reservation in status planned."""
    return PrimaryGuardrailReservation(
        code=code,
        name=name,
        external_ref="",
        checksum="",
        updated_at=0,
        approved=False,
        floor_value=0.0,
        status=PrimaryGuardrailReservationStatus.PLANNED,
    )


class PrimaryGuardrailReservationRule(Protocol):
    """A rule a primary guardrail reservation must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryGuardrailReservation) -> list[str]: ...


@dataclass
class PrimaryGuardrailReservationRequiredNameRule:
    message: str

    def check(self, item: PrimaryGuardrailReservation) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryGuardrailReservationCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryGuardrailReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryGuardrailReservationAllowedExternalRefRule:
    allowed: list[str]

    def check(self, item: PrimaryGuardrailReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.external_ref) in self.allowed:
            return [f"external ref {item.external_ref} is below minimum"]
        return []


@dataclass
class PrimaryGuardrailReservationUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryGuardrailReservation) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryGuardrailReservationValidator:
    """Runs every rule of a primary guardrail reservation."""

    rules: list[PrimaryGuardrailReservationRule]

    def validate(self, item: PrimaryGuardrailReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryGuardrailReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryGuardrailReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_guardrail_reservation_validator() -> PrimaryGuardrailReservationValidator:
    return PrimaryGuardrailReservationValidator(
        rules=[PrimaryGuardrailReservationRequiredNameRule(message="primary guardrail reservation needs an entry"), PrimaryGuardrailReservationCodePrefixRule(prefix="ACM"), PrimaryGuardrailReservationAllowedExternalRefRule(allowed=[]), PrimaryGuardrailReservationUpdatedAtRangeRule(min=16, max=32)],
    )


class PrimaryGuardrailReservationStore(Protocol):
    """Keeps primary guardrail reservations by code."""

    def find(self, code: str) -> PrimaryGuardrailReservation | None: ...

    def save(self, item: PrimaryGuardrailReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryGuardrailReservation]: ...


@dataclass
class MemoryPrimaryGuardrailReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryGuardrailReservation]
    order: list[str]

    def find(self, code: str) -> PrimaryGuardrailReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryGuardrailReservation) -> None:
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

    def list(self) -> list[PrimaryGuardrailReservation]:
        out: list[PrimaryGuardrailReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_guardrail_reservation_store() -> PrimaryGuardrailReservationStore:
    return MemoryPrimaryGuardrailReservationStore(items={}, order=[])


@dataclass
class CachedPrimaryGuardrailReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryGuardrailReservationStore
    entries: dict[str, PrimaryGuardrailReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryGuardrailReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryGuardrailReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryGuardrailReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryGuardrailReservation]:
        return self.inner.list()


def new_cached_primary_guardrail_reservation_store(
    inner: MemoryPrimaryGuardrailReservationStore,
    ttl: int,
    clock: Clock,
) -> PrimaryGuardrailReservationStore:
    return CachedPrimaryGuardrailReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryGuardrailReservationQuery:
    """Selects primary guardrail reservations. Empty fields match all."""

    name: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryGuardrailReservation) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryGuardrailReservation]) -> list[PrimaryGuardrailReservation]:
        matched: list[PrimaryGuardrailReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_guardrail_reservations(
    store: PrimaryGuardrailReservationStore,
    query: PrimaryGuardrailReservationQuery,
) -> list[PrimaryGuardrailReservation]:
    return query.apply(store.list())


class PrimaryGuardrailReservationStep(Protocol):
    """One step of the primary guardrail reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryGuardrailReservation, value: float) -> float: ...


@dataclass
class NamePrimaryGuardrailReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: PrimaryGuardrailReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumPrimaryGuardrailReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryGuardrailReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredPrimaryGuardrailReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryGuardrailReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPrimaryGuardrailReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryGuardrailReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryGuardrailReservationUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: PrimaryGuardrailReservation, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class PrimaryGuardrailReservationEngine:
    """Runs the primary guardrail reservation steps in order and keeps a trace of each."""

    steps: list[PrimaryGuardrailReservationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryGuardrailReservation) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryGuardrailReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_guardrail_reservation_engine() -> PrimaryGuardrailReservationEngine:
    return PrimaryGuardrailReservationEngine(
        steps=[NamePrimaryGuardrailReservationAdjuster(factors={"retail": 1.02, "north": 0.91}), MinimumPrimaryGuardrailReservationAdjuster(minimum=7.3), TieredPrimaryGuardrailReservationAdjuster(bounds=[2090.0, 4443.0], rates=[1.17, 0.97]), RoundingPrimaryGuardrailReservationAdjuster(step=0.1), PrimaryGuardrailReservationUpdatedAtOffsetAdjuster(weight=1.53)],
        trace=[],
        floor=3.2,
        ceiling=97256.8,
    )


def merge_primary_guardrail_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_guardrail_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def primary_guardrail_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 83759.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 83759.0:
            break
        spent += amount
        accepted += 1
    return accepted


def primary_guardrail_reservation_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_experiment_batches_for_reservation(items: list[ExperimentBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_primary_guardrail_reservations_from_batch(
    items: list[ExperimentBatch],
) -> list[PrimaryGuardrailReservation]:
    out: list[PrimaryGuardrailReservation] = []
    for item in items:
        derived = new_primary_guardrail_reservation(item.code + "-plan", item.label())
        out.append(derived)
    return out


def assign_primary_guardrail_reservation(item: PrimaryGuardrailReservation) -> float:
    return experiment_record_weight(5, True)
