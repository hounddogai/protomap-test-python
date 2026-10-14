"""Fallback metric reservations: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.analysis_threshold.analysis_score import (
    normalize_analysis_score_code,
)
from acme_data.domains.experimentation.analysis.analysis_threshold.capped_analysis_rule import CappedAnalysisRule
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class FallbackMetricReservationStatus(StrEnum):
    """Where a fallback metric reservation is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class FallbackMetricReservation:
    """The record of a fallback metric reservation and its current status."""

    code: str
    title: str
    category: str
    cost: float
    label: str
    weight: float
    model_id: str
    status: FallbackMetricReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackMetricReservationStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: FallbackMetricReservationStatus) -> bool:
        match self.status:
            case FallbackMetricReservationStatus.IDLE:
                match next_:
                    case FallbackMetricReservationStatus.DRAINING | FallbackMetricReservationStatus.STOPPED:
                        return True
                return False
            case FallbackMetricReservationStatus.WARMING:
                match next_:
                    case FallbackMetricReservationStatus.READY | FallbackMetricReservationStatus.STOPPED:
                        return True
                return False
            case FallbackMetricReservationStatus.READY:
                return next_ == FallbackMetricReservationStatus.STOPPED
            case FallbackMetricReservationStatus.DRAINING:
                return next_ == FallbackMetricReservationStatus.STOPPED
        return False

    def move_to(self, next_: FallbackMetricReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback metric reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'fallback metric reservation'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.cost - self.weight, 2)

    def copy(self) -> FallbackMetricReservation:
        return FallbackMetricReservation(
            code=self.code,
            title=self.title,
            category=self.category,
            cost=self.cost,
            label=self.label,
            weight=self.weight,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_fallback_metric_reservation(code: str, title: str) -> FallbackMetricReservation:
    """Starts a fallback metric reservation in status idle."""
    return FallbackMetricReservation(
        code=code,
        title=title,
        category="",
        cost=0.0,
        label="",
        weight=0.0,
        model_id="",
        status=FallbackMetricReservationStatus.IDLE,
    )


class FallbackMetricReservationRule(Protocol):
    """A rule a fallback metric reservation must pass. Check returns its problems, or none."""

    def check(self, item: FallbackMetricReservation) -> list[str]: ...


@dataclass
class FallbackMetricReservationRequiredTitleRule:
    message: str

    def check(self, item: FallbackMetricReservation) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackMetricReservationCostRangeRule:
    min: float
    max: float

    def check(self, item: FallbackMetricReservation) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class FallbackMetricReservationRequiredCodeRule:
    message: str

    def check(self, item: FallbackMetricReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackMetricReservationCodeLengthRule:
    max_length: int

    def check(self, item: FallbackMetricReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackMetricReservationValidator:
    """Runs every rule of a fallback metric reservation."""

    rules: list[FallbackMetricReservationRule]

    def validate(self, item: FallbackMetricReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackMetricReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackMetricReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_metric_reservation_validator() -> FallbackMetricReservationValidator:
    return FallbackMetricReservationValidator(
        rules=[FallbackMetricReservationRequiredTitleRule(message="fallback metric reservation needs a value"), FallbackMetricReservationCostRangeRule(min=6.1, max=2462.0), FallbackMetricReservationRequiredCodeRule(message="fallback metric reservation needs a value"), FallbackMetricReservationCodeLengthRule(max_length=80)],
    )


class FallbackMetricReservationStore(Protocol):
    """Keeps fallback metric reservations by code."""

    def find(self, code: str) -> FallbackMetricReservation | None: ...

    def save(self, item: FallbackMetricReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackMetricReservation]: ...


@dataclass
class MemoryFallbackMetricReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackMetricReservation]
    order: list[str]

    def find(self, code: str) -> FallbackMetricReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackMetricReservation) -> None:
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

    def list(self) -> list[FallbackMetricReservation]:
        out: list[FallbackMetricReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_metric_reservation_store() -> FallbackMetricReservationStore:
    return MemoryFallbackMetricReservationStore(items={}, order=[])


@dataclass
class CachedFallbackMetricReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackMetricReservationStore
    entries: dict[str, FallbackMetricReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackMetricReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackMetricReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackMetricReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackMetricReservation]:
        return self.inner.list()


def new_cached_fallback_metric_reservation_store(
    inner: MemoryFallbackMetricReservationStore,
    ttl: int,
    clock: Clock,
) -> FallbackMetricReservationStore:
    return CachedFallbackMetricReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackMetricReservationQuery:
    """Selects fallback metric reservations. Empty fields match all."""

    category: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackMetricReservation) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackMetricReservation]) -> list[FallbackMetricReservation]:
        matched: list[FallbackMetricReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_metric_reservations(
    store: FallbackMetricReservationStore,
    query: FallbackMetricReservationQuery,
) -> list[FallbackMetricReservation]:
    return query.apply(store.list())


class FallbackMetricReservationStep(Protocol):
    """One step of the fallback metric reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackMetricReservation, value: float) -> float: ...


@dataclass
class FallbackMetricReservationWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: FallbackMetricReservation, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class RoundingFallbackMetricReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackMetricReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredFallbackMetricReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackMetricReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedFallbackMetricReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackMetricReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapFallbackMetricReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackMetricReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentFallbackMetricReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackMetricReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackMetricReservationEngine:
    """Runs the fallback metric reservation steps in order and keeps a trace of each."""

    steps: list[FallbackMetricReservationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: FallbackMetricReservation) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackMetricReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_fallback_metric_reservation_engine(flags: Registry) -> FallbackMetricReservationEngine:
    return FallbackMetricReservationEngine(
        steps=[FallbackMetricReservationWeightOffsetAdjuster(weight=1.92), RoundingFallbackMetricReservationAdjuster(step=0.25), TieredFallbackMetricReservationAdjuster(bounds=[4783.0, 9956.0], rates=[1.06, 1.12]), FlaggedFallbackMetricReservationAdjuster(flags=flags, flag="fallback-metric-reservation-rolling", percent=-7.7), CapFallbackMetricReservationAdjuster(cap=38459.0), PercentFallbackMetricReservationAdjuster(percent=22.5)],
        trace=[],
        floor=4.3,
        ceiling=86616.2,
    )


@dataclass
class FallbackMetricReservationView:
    """How screens and exports show a fallback metric reservation."""

    code_text: str
    title_text: str
    category_text: str
    cost: str
    label: str
    weight: str
    model_id: str
    status_label: str


def to_fallback_metric_reservation_view(item: FallbackMetricReservation) -> FallbackMetricReservationView:
    return FallbackMetricReservationView(
        code_text=truncate(item.code, 80),
        title_text=item.title,
        category_text=truncate(item.category, 40),
        cost=format(item.cost, ".2f"),
        label=item.label,
        weight=format(item.weight, ".2f"),
        model_id=truncate(item.model_id, 80),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_metric_reservation_views(
    items: list[FallbackMetricReservation],
) -> list[FallbackMetricReservationView]:
    views: list[FallbackMetricReservationView] = []
    for item in items:
        views.append(to_fallback_metric_reservation_view(item))
    return views


def sum_fallback_metric_reservation_view(view: FallbackMetricReservationView) -> float:
    parsed_cost = float(view.cost)
    parsed_weight = float(view.weight)
    return parsed_cost + parsed_weight


@dataclass
class FallbackMetricReservationCoordinator:
    """Moves fallback metric reservations through their life cycle and keeps a journal of what it did."""

    store: FallbackMetricReservationStore
    validator: FallbackMetricReservationValidator
    clock: Clock
    journal: list[str]
    engine: FallbackMetricReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback metric reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackMetricReservationStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback metric reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackMetricReservationStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback metric reservation {code} not found")
        result = self.engine.compute(item)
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


def new_fallback_metric_reservation_coordinator(
    store: FallbackMetricReservationStore,
    clock: Clock,
    flags: Registry,
) -> FallbackMetricReservationCoordinator:
    return FallbackMetricReservationCoordinator(
        store=store,
        validator=default_fallback_metric_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_metric_reservation_engine(flags),
    )


def classify_fallback_metric_reservation(score: float) -> str:
    """Names the band a fallback metric reservation score falls in."""
    if score < 49.6:
        return "low"
    if score < 55.6:
        return "minimal"
    if score < 69.0:
        return "elevated"
    return "medium"


def fallback_metric_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_capped_analysis_rules_for_reservation(items: list[CappedAnalysisRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_fallback_metric_reservations_from_rule(
    items: list[CappedAnalysisRule],
) -> list[FallbackMetricReservation]:
    out: list[FallbackMetricReservation] = []
    for item in items:
        derived = new_fallback_metric_reservation(item.code + "-next", item.label())
        out.append(derived)
    return out


def reconcile_fallback_metric_reservation(item: FallbackMetricReservation) -> str:
    return normalize_analysis_score_code(item.code)
