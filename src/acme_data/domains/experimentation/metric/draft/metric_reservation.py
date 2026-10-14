"""Metric reservations: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class MetricReservationStatus(StrEnum):
    """Where a metric reservation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class MetricReservation:
    """One metric reservation, with what the planners need to act on it."""

    code: str
    label: str
    column: str
    minimum: float
    feature_name: str
    status: MetricReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricReservationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: MetricReservationStatus) -> bool:
        match self.status:
            case MetricReservationStatus.PLANNED:
                match next_:
                    case MetricReservationStatus.IN_PROGRESS | MetricReservationStatus.COMPLETED:
                        return True
                return False
            case MetricReservationStatus.SCHEDULED:
                return next_ == MetricReservationStatus.IN_PROGRESS or next_ == MetricReservationStatus.CANCELLED
            case MetricReservationStatus.IN_PROGRESS:
                return next_ == MetricReservationStatus.COMPLETED or next_ == MetricReservationStatus.CANCELLED
            case MetricReservationStatus.COMPLETED:
                match next_:
                    case MetricReservationStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: MetricReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return self.minimum

    def copy(self) -> MetricReservation:
        return MetricReservation(
            code=self.code,
            label=self.label,
            column=self.column,
            minimum=self.minimum,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_metric_reservation(code: str, label: str) -> MetricReservation:
    """Starts a metric reservation in status planned."""
    return MetricReservation(
        code=code,
        label=label,
        column="",
        minimum=0.0,
        feature_name="",
        status=MetricReservationStatus.PLANNED,
    )


class MetricReservationRule(Protocol):
    """A rule a metric reservation must pass. Check returns its problems, or none."""

    def check(self, item: MetricReservation) -> list[str]: ...


@dataclass
class MetricReservationCodePrefixRule:
    prefix: str

    def check(self, item: MetricReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MetricReservationFeatureNameLengthRule:
    max_length: int

    def check(self, item: MetricReservation) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricReservationColumnLengthRule:
    max_length: int

    def check(self, item: MetricReservation) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricReservationValidator:
    """Runs every rule of a metric reservation."""

    rules: list[MetricReservationRule]

    def validate(self, item: MetricReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MetricReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_reservation_validator() -> MetricReservationValidator:
    return MetricReservationValidator(
        rules=[MetricReservationCodePrefixRule(prefix="X"), MetricReservationFeatureNameLengthRule(max_length=32), MetricReservationColumnLengthRule(max_length=64)],
    )


class MetricReservationStore(Protocol):
    """Keeps metric reservations by code."""

    def find(self, code: str) -> MetricReservation | None: ...

    def save(self, item: MetricReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricReservation]: ...


@dataclass
class MemoryMetricReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricReservation]
    order: list[str]

    def find(self, code: str) -> MetricReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricReservation) -> None:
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

    def list(self) -> list[MetricReservation]:
        out: list[MetricReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_reservation_store() -> MetricReservationStore:
    return MemoryMetricReservationStore(items={}, order=[])


@dataclass
class CachedMetricReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricReservationStore
    entries: dict[str, MetricReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricReservation]:
        return self.inner.list()


def new_cached_metric_reservation_store(
    inner: MemoryMetricReservationStore,
    ttl: int,
    clock: Clock,
) -> MetricReservationStore:
    return CachedMetricReservationStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricReservationQuery:
    """Selects metric reservations. Empty fields match all."""

    label: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: MetricReservation) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricReservation]) -> list[MetricReservation]:
        matched: list[MetricReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_reservations(
    store: MetricReservationStore,
    query: MetricReservationQuery,
) -> list[MetricReservation]:
    return query.apply(store.list())


class MetricReservationStep(Protocol):
    """One step of the metric reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MetricReservation, value: float) -> float: ...


@dataclass
class LabelMetricReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: MetricReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingMetricReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MetricReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentMetricReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MetricReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumMetricReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MetricReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredMetricReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MetricReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MetricReservationEngine:
    """Runs the metric reservation steps in order and keeps a trace of each."""

    steps: list[MetricReservationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: MetricReservation) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MetricReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_metric_reservation_engine() -> MetricReservationEngine:
    return MetricReservationEngine(
        steps=[LabelMetricReservationAdjuster(factors={"east": 1.29, "retail": 0.98}), RoundingMetricReservationAdjuster(step=0.25), PercentMetricReservationAdjuster(percent=-4.2), MinimumMetricReservationAdjuster(minimum=22.5), TieredMetricReservationAdjuster(bounds=[5777.0, 7774.0, 8148.0, 9375.0], rates=[0.8, 0.89, 1.18, 1.02])],
        trace=[],
        floor=2.9,
        ceiling=52822.7,
    )


@dataclass
class MetricReservationView:
    """How screens and exports show a metric reservation."""

    code: str
    label: str
    column: str
    minimum: str
    feature_name: str
    status_label: str


def to_metric_reservation_view(item: MetricReservation) -> MetricReservationView:
    return MetricReservationView(
        code=item.code,
        label=item.label,
        column=item.column,
        minimum=format(item.minimum, ".2f"),
        feature_name=truncate(item.feature_name, 40),
        status_label=f"{item.status}".upper(),
    )


def to_metric_reservation_views(items: list[MetricReservation]) -> list[MetricReservationView]:
    views: list[MetricReservationView] = []
    for item in items:
        views.append(to_metric_reservation_view(item))
    return views


def sum_metric_reservation_view(view: MetricReservationView) -> float:
    parsed_minimum = float(view.minimum)
    return parsed_minimum


@dataclass
class MetricReservationDesk:
    """Moves metric reservations through their life cycle and keeps a journal of what it did."""

    store: MetricReservationStore
    validator: MetricReservationValidator
    clock: Clock
    journal: list[str]
    engine: MetricReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(MetricReservationStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MetricReservationStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric reservation {code} not found")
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


def new_metric_reservation_desk(store: MetricReservationStore, clock: Clock) -> MetricReservationDesk:
    return MetricReservationDesk(
        store=store,
        validator=default_metric_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_metric_reservation_engine(),
    )


def metric_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def normalize_metric_reservation_code(code: str) -> str:
    """Puts a metric reservation code in its canonical MR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MR-"):
        return clean
    return f"MR-{clean.replace(' ', '-')}"


def classify_metric_reservation(score: float) -> str:
    """Names the band a metric reservation score falls in."""
    if score < 16.6:
        return "ok"
    if score < 29.1:
        return "minimal"
    if score < 89.3:
        return "high"
    return "low"


def metric_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.11
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
