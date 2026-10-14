"""Experiment reservations: the record, its validation rules, stores, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.seasonal_exposure_template.fallback_exposure_score import (
    FallbackExposureScore,
)
from acme_data.domains.experimentation.exposure.seasonal_exposure_template.seasonal_exposure_template import (
    seasonal_exposure_template_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ExperimentReservationStatus(StrEnum):
    """Where a experiment reservation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ExperimentReservation:
    """A experiment reservation as the experiment team keeps it."""

    code: str
    name: str
    segment: str
    version: int
    notes: str
    bytes_scanned: int
    attributes: dict[str, str]
    column: str
    status: ExperimentReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentReservationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ExperimentReservationStatus) -> bool:
        match self.status:
            case ExperimentReservationStatus.DRAFT:
                return next_ == ExperimentReservationStatus.PENDING or next_ == ExperimentReservationStatus.CLOSED
            case ExperimentReservationStatus.PENDING:
                return next_ == ExperimentReservationStatus.ACTIVE or next_ == ExperimentReservationStatus.SUSPENDED
            case ExperimentReservationStatus.ACTIVE:
                return next_ == ExperimentReservationStatus.SUSPENDED or next_ == ExperimentReservationStatus.CLOSED
            case ExperimentReservationStatus.SUSPENDED:
                match next_:
                    case ExperimentReservationStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ExperimentReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_load(self) -> float:
        return round(float(self.version) - float(self.bytes_scanned), 2)

    def copy(self) -> ExperimentReservation:
        return ExperimentReservation(
            code=self.code,
            name=self.name,
            segment=self.segment,
            version=self.version,
            notes=self.notes,
            bytes_scanned=self.bytes_scanned,
            attributes=self.attributes,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_experiment_reservation(code: str, name: str) -> ExperimentReservation:
    """Starts a experiment reservation in status draft."""
    return ExperimentReservation(
        code=code,
        name=name,
        segment="",
        version=0,
        notes="",
        bytes_scanned=0,
        attributes={},
        column="",
        status=ExperimentReservationStatus.DRAFT,
    )


class ExperimentReservationRule(Protocol):
    """A rule a experiment reservation must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentReservation) -> list[str]: ...


@dataclass
class ExperimentReservationRequiredNameRule:
    message: str

    def check(self, item: ExperimentReservation) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentReservationBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: ExperimentReservation) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExperimentReservationAllowedNotesRule:
    allowed: list[str]

    def check(self, item: ExperimentReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.notes) in self.allowed:
            return [f"notes {item.notes} is above maximum"]
        return []


@dataclass
class ExperimentReservationValidator:
    """Runs every rule of a experiment reservation."""

    rules: list[ExperimentReservationRule]

    def validate(self, item: ExperimentReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExperimentReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_reservation_validator() -> ExperimentReservationValidator:
    return ExperimentReservationValidator(
        rules=[ExperimentReservationRequiredNameRule(message="experiment reservation needs an entry"), ExperimentReservationBytesScannedRangeRule(min=32, max=255), ExperimentReservationAllowedNotesRule(allowed=["batched", "legacy", "regional"])],
    )


class ExperimentReservationStore(Protocol):
    """Keeps experiment reservations by code."""

    def find(self, code: str) -> ExperimentReservation | None: ...

    def save(self, item: ExperimentReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExperimentReservation]: ...


@dataclass
class MemoryExperimentReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExperimentReservation]
    order: list[str]

    def find(self, code: str) -> ExperimentReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExperimentReservation) -> None:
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

    def list(self) -> list[ExperimentReservation]:
        out: list[ExperimentReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_experiment_reservation_store() -> ExperimentReservationStore:
    return MemoryExperimentReservationStore(items={}, order=[])


@dataclass
class CachedExperimentReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExperimentReservationStore
    entries: dict[str, ExperimentReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExperimentReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExperimentReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExperimentReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExperimentReservation]:
        return self.inner.list()


def new_cached_experiment_reservation_store(
    inner: MemoryExperimentReservationStore,
    ttl: int,
    clock: Clock,
) -> ExperimentReservationStore:
    return CachedExperimentReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ExperimentReservationQuery:
    """Selects experiment reservations. Empty fields match all."""

    segment: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExperimentReservation) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExperimentReservation]) -> list[ExperimentReservation]:
        matched: list[ExperimentReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_experiment_reservations(
    store: ExperimentReservationStore,
    query: ExperimentReservationQuery,
) -> list[ExperimentReservation]:
    return query.apply(store.list())


class ExperimentReservationFactor(Protocol):
    """One step of the experiment reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExperimentReservation, value: float) -> float: ...


@dataclass
class MinimumExperimentReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExperimentReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapExperimentReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExperimentReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredExperimentReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExperimentReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedExperimentReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExperimentReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExperimentReservationBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: ExperimentReservation, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class RoundingExperimentReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExperimentReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ExperimentReservationEngine:
    """Runs the experiment reservation steps in order and keeps a trace of each."""

    steps: list[ExperimentReservationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ExperimentReservation) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[ExperimentReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_experiment_reservation_engine(flags: Registry) -> ExperimentReservationEngine:
    return ExperimentReservationEngine(
        steps=[MinimumExperimentReservationAdjuster(minimum=34.5), CapExperimentReservationAdjuster(cap=42310.0), TieredExperimentReservationAdjuster(bounds=[587.0, 6047.0, 9828.0], rates=[1.12, 0.98, 1.12]), FlaggedExperimentReservationAdjuster(flags=flags, flag="experiment-reservation-lenient", percent=-9.2), ExperimentReservationBytesScannedOffsetAdjuster(weight=0.99), RoundingExperimentReservationAdjuster(step=0.05)],
        trace=[],
        floor=4.0,
        ceiling=31983.3,
    )


@dataclass
class ExperimentReservationView:
    """How screens and exports show a experiment reservation."""

    code: str
    name_text: str
    segment: str
    version: str
    notes_text: str
    bytes_scanned: str
    column: str
    status_label: str


def to_experiment_reservation_view(item: ExperimentReservation) -> ExperimentReservationView:
    return ExperimentReservationView(
        code=truncate(item.code, 120),
        name_text=truncate(item.name, 120),
        segment=truncate(item.segment, 80),
        version=str(item.version),
        notes_text=item.notes,
        bytes_scanned=str(item.bytes_scanned),
        column=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_experiment_reservation_views(items: list[ExperimentReservation]) -> list[ExperimentReservationView]:
    views: list[ExperimentReservationView] = []
    for item in items:
        views.append(to_experiment_reservation_view(item))
    return views


def sum_experiment_reservation_view(view: ExperimentReservationView) -> float:
    parsed_version = int(view.version)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_version) + float(parsed_bytes_scanned)


def experiment_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.59
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_experiment_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("experiment-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_fallback_exposure_scores_for_reservation(items: list[FallbackExposureScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_experiment_reservations_from_score(items: list[FallbackExposureScore]) -> list[ExperimentReservation]:
    out: list[ExperimentReservation] = []
    for item in items:
        derived = new_experiment_reservation(item.code + "-next", item.label())
        out.append(derived)
    return out


def resolve_experiment_reservation(item: ExperimentReservation) -> float:
    return seasonal_exposure_template_weight(3, True)
