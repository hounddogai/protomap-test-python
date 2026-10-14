"""Evaluation reservations: the record, its stores, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.rollback_bundle.fallback_rollback_bundle import (
    FallbackRollbackBundle,
    normalize_fallback_rollback_bundle_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class EvaluationReservationStatus(StrEnum):
    """Where a evaluation reservation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class EvaluationReservation:
    """A evaluation reservation as the evaluation team keeps it."""

    code: str
    title: str
    unit: str
    accuracy: float
    budget: float
    freshness_hours: int
    status: EvaluationReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationReservationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: EvaluationReservationStatus) -> bool:
        match self.status:
            case EvaluationReservationStatus.PLANNED:
                return next_ == EvaluationReservationStatus.IN_PROGRESS
            case EvaluationReservationStatus.SCHEDULED:
                match next_:
                    case EvaluationReservationStatus.IN_PROGRESS | EvaluationReservationStatus.COMPLETED:
                        return True
                return False
            case EvaluationReservationStatus.IN_PROGRESS:
                return next_ == EvaluationReservationStatus.COMPLETED or next_ == EvaluationReservationStatus.CANCELLED
            case EvaluationReservationStatus.COMPLETED:
                return next_ == EvaluationReservationStatus.CANCELLED
        return False

    def move_to(self, next_: EvaluationReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_value(self) -> float:
        return round(float(self.freshness_hours) + self.budget, 2)

    def copy(self) -> EvaluationReservation:
        return EvaluationReservation(
            code=self.code,
            title=self.title,
            unit=self.unit,
            accuracy=self.accuracy,
            budget=self.budget,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_evaluation_reservation(code: str, title: str) -> EvaluationReservation:
    """Starts a evaluation reservation in status planned."""
    return EvaluationReservation(
        code=code,
        title=title,
        unit="",
        accuracy=0.0,
        budget=0.0,
        freshness_hours=0,
        status=EvaluationReservationStatus.PLANNED,
    )


class EvaluationReservationStore(Protocol):
    """Keeps evaluation reservations by code."""

    def find(self, code: str) -> EvaluationReservation | None: ...

    def save(self, item: EvaluationReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[EvaluationReservation]: ...


@dataclass
class MemoryEvaluationReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, EvaluationReservation]
    order: list[str]

    def find(self, code: str) -> EvaluationReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: EvaluationReservation) -> None:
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

    def list(self) -> list[EvaluationReservation]:
        out: list[EvaluationReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_evaluation_reservation_store() -> EvaluationReservationStore:
    return MemoryEvaluationReservationStore(items={}, order=[])


@dataclass
class CachedEvaluationReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryEvaluationReservationStore
    entries: dict[str, EvaluationReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> EvaluationReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> EvaluationReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: EvaluationReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[EvaluationReservation]:
        return self.inner.list()


def new_cached_evaluation_reservation_store(
    inner: MemoryEvaluationReservationStore,
    ttl: int,
    clock: Clock,
) -> EvaluationReservationStore:
    return CachedEvaluationReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class EvaluationReservationQuery:
    """Selects evaluation reservations. Empty fields match all."""

    unit: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: EvaluationReservation) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[EvaluationReservation]) -> list[EvaluationReservation]:
        matched: list[EvaluationReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_evaluation_reservations(
    store: EvaluationReservationStore,
    query: EvaluationReservationQuery,
) -> list[EvaluationReservation]:
    return query.apply(store.list())


class EvaluationReservationModifier(Protocol):
    """One step of the evaluation reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: EvaluationReservation, value: float) -> float: ...


@dataclass
class UnitEvaluationReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: EvaluationReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredEvaluationReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: EvaluationReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumEvaluationReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: EvaluationReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class EvaluationReservationAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: EvaluationReservation, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class RoundingEvaluationReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: EvaluationReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedEvaluationReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: EvaluationReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class EvaluationReservationEngine:
    """Runs the evaluation reservation steps in order and keeps a trace of each."""

    steps: list[EvaluationReservationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: EvaluationReservation) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[EvaluationReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_evaluation_reservation_engine(flags: Registry) -> EvaluationReservationEngine:
    return EvaluationReservationEngine(
        steps=[UnitEvaluationReservationAdjuster(factors={"west": 1.34, "north": 1.11}), TieredEvaluationReservationAdjuster(bounds=[2222.0, 5131.0, 7745.0], rates=[0.86, 1.01, 1.19]), MinimumEvaluationReservationAdjuster(minimum=8.9), EvaluationReservationAccuracyOffsetAdjuster(weight=1.46), RoundingEvaluationReservationAdjuster(step=5.0), FlaggedEvaluationReservationAdjuster(flags=flags, flag="evaluation-reservation-seasonal", percent=-2.8)],
        trace=[],
        floor=3.4,
        ceiling=73104.4,
    )


@dataclass
class EvaluationReservationReport:
    """Totals of evaluation reservations by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_evaluation_reservation_report(
    title: str,
    items: list[EvaluationReservation],
    clock: Clock,
) -> EvaluationReservationReport:
    groups: dict[str, list[EvaluationReservation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[EvaluationReservation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return EvaluationReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def evaluation_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 2681.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 2681.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_evaluation_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("evaluation-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_evaluation_reservation_code(code: str) -> str:
    """Puts a evaluation reservation code in its canonical ER- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ER-"):
        return clean
    return f"ER-{clean.replace(' ', '-')}"


def summarize_fallback_rollback_bundles_for_reservation(items: list[FallbackRollbackBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_evaluation_reservations_from_bundle(items: list[FallbackRollbackBundle]) -> list[EvaluationReservation]:
    out: list[EvaluationReservation] = []
    for item in items:
        derived = new_evaluation_reservation(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def summarize_evaluation_reservation(item: EvaluationReservation) -> str:
    return normalize_fallback_rollback_bundle_code(item.code)
