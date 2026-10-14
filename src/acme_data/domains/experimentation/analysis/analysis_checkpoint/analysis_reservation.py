"""Analysis reservations: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.quota.regional_experiment_score import RegionalExperimentScore
from acme_data.domains.experimentation.experiment.quota.seasonal_experiment_budget import (
    classify_seasonal_experiment_budget,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class AnalysisReservationStatus(StrEnum):
    """Where a analysis reservation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AnalysisReservation:
    """A analysis reservation. Its code is unique within a tenant."""

    code: str
    name: str
    updated_at: int
    amount: float
    ends_at: int
    grace_days: int
    ratio: float
    status: AnalysisReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisReservationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AnalysisReservationStatus) -> bool:
        match self.status:
            case AnalysisReservationStatus.PLANNED:
                match next_:
                    case AnalysisReservationStatus.CANCELLED:
                        return True
                return False
            case AnalysisReservationStatus.SCHEDULED:
                return next_ == AnalysisReservationStatus.COMPLETED
            case AnalysisReservationStatus.IN_PROGRESS:
                return next_ == AnalysisReservationStatus.COMPLETED
            case AnalysisReservationStatus.COMPLETED:
                match next_:
                    case AnalysisReservationStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: AnalysisReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_total(self) -> float:
        return round(self.ratio - float(self.grace_days), 2)

    def copy(self) -> AnalysisReservation:
        return AnalysisReservation(
            code=self.code,
            name=self.name,
            updated_at=self.updated_at,
            amount=self.amount,
            ends_at=self.ends_at,
            grace_days=self.grace_days,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_analysis_reservation(code: str, name: str) -> AnalysisReservation:
    """Starts a analysis reservation in status planned."""
    return AnalysisReservation(
        code=code,
        name=name,
        updated_at=0,
        amount=0.0,
        ends_at=0,
        grace_days=0,
        ratio=0.0,
        status=AnalysisReservationStatus.PLANNED,
    )


class AnalysisReservationRule(Protocol):
    """A rule a analysis reservation must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisReservation) -> list[str]: ...


@dataclass
class AnalysisReservationGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: AnalysisReservation) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AnalysisReservationUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: AnalysisReservation) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AnalysisReservationAmountRangeRule:
    min: float
    max: float

    def check(self, item: AnalysisReservation) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class AnalysisReservationAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AnalysisReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class AnalysisReservationCodeLengthRule:
    max_length: int

    def check(self, item: AnalysisReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisReservationValidator:
    """Runs every rule of a analysis reservation."""

    rules: list[AnalysisReservationRule]

    def validate(self, item: AnalysisReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AnalysisReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_reservation_validator() -> AnalysisReservationValidator:
    return AnalysisReservationValidator(
        rules=[AnalysisReservationGraceDaysRangeRule(min=120, max=255), AnalysisReservationUpdatedAtRangeRule(min=32, max=1000), AnalysisReservationAmountRangeRule(min=8.4, max=4264.9), AnalysisReservationAllowedCodeRule(allowed=["global", "strict", "lenient"]), AnalysisReservationCodeLengthRule(max_length=1000)],
    )


class AnalysisReservationStore(Protocol):
    """Keeps analysis reservations by code."""

    def find(self, code: str) -> AnalysisReservation | None: ...

    def save(self, item: AnalysisReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AnalysisReservation]: ...


@dataclass
class MemoryAnalysisReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AnalysisReservation]
    order: list[str]

    def find(self, code: str) -> AnalysisReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AnalysisReservation) -> None:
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

    def list(self) -> list[AnalysisReservation]:
        out: list[AnalysisReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_analysis_reservation_store() -> AnalysisReservationStore:
    return MemoryAnalysisReservationStore(items={}, order=[])


@dataclass
class CachedAnalysisReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAnalysisReservationStore
    entries: dict[str, AnalysisReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AnalysisReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AnalysisReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AnalysisReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AnalysisReservation]:
        return self.inner.list()


def new_cached_analysis_reservation_store(
    inner: MemoryAnalysisReservationStore,
    ttl: int,
    clock: Clock,
) -> AnalysisReservationStore:
    return CachedAnalysisReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AnalysisReservationQuery:
    """Selects analysis reservations. Empty fields match all."""

    name: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: AnalysisReservation) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AnalysisReservation]) -> list[AnalysisReservation]:
        matched: list[AnalysisReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_analysis_reservations(
    store: AnalysisReservationStore,
    query: AnalysisReservationQuery,
) -> list[AnalysisReservation]:
    return query.apply(store.list())


class AnalysisReservationFactor(Protocol):
    """One step of the analysis reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AnalysisReservation, value: float) -> float: ...


@dataclass
class CapAnalysisReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AnalysisReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentAnalysisReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AnalysisReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredAnalysisReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AnalysisReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumAnalysisReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AnalysisReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AnalysisReservationEngine:
    """Runs the analysis reservation steps in order and keeps a trace of each."""

    steps: list[AnalysisReservationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AnalysisReservation) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[AnalysisReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_analysis_reservation_engine() -> AnalysisReservationEngine:
    return AnalysisReservationEngine(
        steps=[CapAnalysisReservationAdjuster(cap=41502.0), PercentAnalysisReservationAdjuster(percent=-10.1), TieredAnalysisReservationAdjuster(bounds=[5197.0, 8363.0], rates=[0.82, 1.02]), MinimumAnalysisReservationAdjuster(minimum=31.0)],
        trace=[],
        floor=1.6,
        ceiling=97490.6,
    )


@dataclass
class AnalysisReservationManager:
    """Moves analysis reservations through their life cycle and keeps a journal of what it did."""

    store: AnalysisReservationStore
    validator: AnalysisReservationValidator
    clock: Clock
    journal: list[str]
    engine: AnalysisReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(AnalysisReservationStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AnalysisReservationStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis reservation {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_analysis_reservation_manager(store: AnalysisReservationStore, clock: Clock) -> AnalysisReservationManager:
    return AnalysisReservationManager(
        store=store,
        validator=default_analysis_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_analysis_reservation_engine(),
    )


def normalize_analysis_reservation_code(code: str) -> str:
    """Puts a analysis reservation code in its canonical AR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AR-"):
        return clean
    return f"AR-{clean.replace(' ', '-')}"


def analysis_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def analysis_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.59
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def analysis_reservation_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_regional_experiment_scores_for_reservation(items: list[RegionalExperimentScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_analysis_reservations_from_score(items: list[RegionalExperimentScore]) -> list[AnalysisReservation]:
    out: list[AnalysisReservation] = []
    for item in items:
        derived = new_analysis_reservation(item.code + "-next", item.label())
        out.append(derived)
    return out


def resolve_analysis_reservation(item: AnalysisReservation) -> str:
    return classify_seasonal_experiment_budget(item.adjusted_total())
