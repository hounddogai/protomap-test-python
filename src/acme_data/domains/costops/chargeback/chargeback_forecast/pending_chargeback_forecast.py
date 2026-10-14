"""Pending chargeback forecasts: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.storage_tier.preference.primary_storage_tier_agreement import (
    PrimaryStorageTierAgreement,
    normalize_primary_storage_tier_agreement_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class PendingChargebackForecastStatus(StrEnum):
    """Where a pending chargeback forecast is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingChargebackForecast:
    """The record of a pending chargeback forecast and its current status."""

    code: str
    label: str
    approved: bool
    freshness_hours: int
    maximum: float
    priority: int
    ceiling: float
    floor_value: float
    weight: float
    unit: str
    checksum: str
    status: PendingChargebackForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingChargebackForecastStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingChargebackForecastStatus) -> bool:
        match self.status:
            case PendingChargebackForecastStatus.PLANNED:
                match next_:
                    case PendingChargebackForecastStatus.IN_PROGRESS | PendingChargebackForecastStatus.CANCELLED:
                        return True
                return False
            case PendingChargebackForecastStatus.SCHEDULED:
                return next_ == PendingChargebackForecastStatus.COMPLETED
            case PendingChargebackForecastStatus.IN_PROGRESS:
                match next_:
                    case PendingChargebackForecastStatus.COMPLETED | PendingChargebackForecastStatus.CANCELLED:
                        return True
                return False
            case PendingChargebackForecastStatus.COMPLETED:
                match next_:
                    case PendingChargebackForecastStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingChargebackForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending chargeback forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_volume(self) -> float:
        return round(self.maximum + self.weight, 2)

    def copy(self) -> PendingChargebackForecast:
        return PendingChargebackForecast(
            code=self.code,
            label=self.label,
            approved=self.approved,
            freshness_hours=self.freshness_hours,
            maximum=self.maximum,
            priority=self.priority,
            ceiling=self.ceiling,
            floor_value=self.floor_value,
            weight=self.weight,
            unit=self.unit,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_pending_chargeback_forecast(code: str, label: str) -> PendingChargebackForecast:
    """Starts a pending chargeback forecast in status planned."""
    return PendingChargebackForecast(
        code=code,
        label=label,
        approved=False,
        freshness_hours=0,
        maximum=0.0,
        priority=0,
        ceiling=0.0,
        floor_value=0.0,
        weight=0.0,
        unit="",
        checksum="",
        status=PendingChargebackForecastStatus.PLANNED,
    )


class PendingChargebackForecastRule(Protocol):
    """A rule a pending chargeback forecast must pass. Check returns its problems, or none."""

    def check(self, item: PendingChargebackForecast) -> list[str]: ...


@dataclass
class PendingChargebackForecastCodePrefixRule:
    prefix: str

    def check(self, item: PendingChargebackForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingChargebackForecastRequiredCodeRule:
    message: str

    def check(self, item: PendingChargebackForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingChargebackForecastLabelLengthRule:
    max_length: int

    def check(self, item: PendingChargebackForecast) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingChargebackForecastValidator:
    """Runs every rule of a pending chargeback forecast."""

    rules: list[PendingChargebackForecastRule]

    def validate(self, item: PendingChargebackForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingChargebackForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingChargebackForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_chargeback_forecast_validator() -> PendingChargebackForecastValidator:
    return PendingChargebackForecastValidator(
        rules=[PendingChargebackForecastCodePrefixRule(prefix="ACM"), PendingChargebackForecastRequiredCodeRule(message="pending chargeback forecast needs this field"), PendingChargebackForecastLabelLengthRule(max_length=80)],
    )


class PendingChargebackForecastStore(Protocol):
    """Keeps pending chargeback forecasts by code."""

    def find(self, code: str) -> PendingChargebackForecast | None: ...

    def save(self, item: PendingChargebackForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingChargebackForecast]: ...


@dataclass
class MemoryPendingChargebackForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingChargebackForecast]
    order: list[str]

    def find(self, code: str) -> PendingChargebackForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingChargebackForecast) -> None:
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

    def list(self) -> list[PendingChargebackForecast]:
        out: list[PendingChargebackForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_chargeback_forecast_store() -> PendingChargebackForecastStore:
    return MemoryPendingChargebackForecastStore(items={}, order=[])


@dataclass
class CachedPendingChargebackForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingChargebackForecastStore
    entries: dict[str, PendingChargebackForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingChargebackForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingChargebackForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingChargebackForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingChargebackForecast]:
        return self.inner.list()


def new_cached_pending_chargeback_forecast_store(
    inner: MemoryPendingChargebackForecastStore,
    ttl: int,
    clock: Clock,
) -> PendingChargebackForecastStore:
    return CachedPendingChargebackForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingChargebackForecastQuery:
    """Selects pending chargeback forecasts. Empty fields match all."""

    unit: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingChargebackForecast) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingChargebackForecast]) -> list[PendingChargebackForecast]:
        matched: list[PendingChargebackForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_chargeback_forecasts(
    store: PendingChargebackForecastStore,
    query: PendingChargebackForecastQuery,
) -> list[PendingChargebackForecast]:
    return query.apply(store.list())


class PendingChargebackForecastFactor(Protocol):
    """One step of the pending chargeback forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingChargebackForecast, value: float) -> float: ...


@dataclass
class PendingChargebackForecastFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: PendingChargebackForecast, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class UnitPendingChargebackForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: PendingChargebackForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedPendingChargebackForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingChargebackForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPendingChargebackForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingChargebackForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredPendingChargebackForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingChargebackForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PendingChargebackForecastEngine:
    """Runs the pending chargeback forecast steps in order and keeps a trace of each."""

    steps: list[PendingChargebackForecastFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingChargebackForecast) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[PendingChargebackForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_chargeback_forecast_engine(flags: Registry) -> PendingChargebackForecastEngine:
    return PendingChargebackForecastEngine(
        steps=[PendingChargebackForecastFloorValueOffsetAdjuster(weight=0.19), UnitPendingChargebackForecastAdjuster(factors={"north": 0.98}), FlaggedPendingChargebackForecastAdjuster(flags=flags, flag="pending-chargeback-forecast-batched", percent=4.1), CapPendingChargebackForecastAdjuster(cap=28398.0), TieredPendingChargebackForecastAdjuster(bounds=[5873.0, 6582.0], rates=[0.85, 0.94])],
        trace=[],
        floor=3.5,
        ceiling=76078.6,
    )


@dataclass
class PendingChargebackForecastView:
    """How screens and exports show a pending chargeback forecast."""

    code_text: str
    label: str
    approved_text: str
    freshness_hours: str
    maximum: str
    priority: str
    ceiling: str
    floor_value_text: str
    weight: str
    unit: str
    checksum: str
    status_label: str


def to_pending_chargeback_forecast_view(item: PendingChargebackForecast) -> PendingChargebackForecastView:
    return PendingChargebackForecastView(
        code_text=item.code,
        label=item.label,
        approved_text=f"{item.approved}",
        freshness_hours=str(item.freshness_hours),
        maximum=format(item.maximum, ".2f"),
        priority=str(item.priority),
        ceiling=format(item.ceiling, ".2f"),
        floor_value_text=format(item.floor_value, ".2f"),
        weight=format(item.weight, ".2f"),
        unit=truncate(item.unit, 40),
        checksum=truncate(item.checksum, 120),
        status_label=f"{item.status}".upper(),
    )


def to_pending_chargeback_forecast_views(
    items: list[PendingChargebackForecast],
) -> list[PendingChargebackForecastView]:
    views: list[PendingChargebackForecastView] = []
    for item in items:
        views.append(to_pending_chargeback_forecast_view(item))
    return views


def sum_pending_chargeback_forecast_view(view: PendingChargebackForecastView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_maximum = float(view.maximum)
    parsed_priority = int(view.priority)
    return float(parsed_freshness_hours) + parsed_maximum + float(parsed_priority)


@dataclass
class PendingChargebackForecastService:
    """Moves pending chargeback forecasts through their life cycle and keeps a journal of what it did."""

    store: PendingChargebackForecastStore
    validator: PendingChargebackForecastValidator
    clock: Clock
    journal: list[str]
    engine: PendingChargebackForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending chargeback forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingChargebackForecastStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending chargeback forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingChargebackForecastStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending chargeback forecast {code} not found")
        result = self.engine.price(item)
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


def new_pending_chargeback_forecast_service(
    store: PendingChargebackForecastStore,
    clock: Clock,
    flags: Registry,
) -> PendingChargebackForecastService:
    return PendingChargebackForecastService(
        store=store,
        validator=default_pending_chargeback_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_chargeback_forecast_engine(flags),
    )


def pending_chargeback_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.21
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_pending_chargeback_forecast(score: float) -> str:
    """Names the band a pending chargeback forecast score falls in."""
    if score < 3.7:
        return "high"
    if score < 55.3:
        return "watch"
    if score < 81.7:
        return "medium"
    if score < 99.1:
        return "ok"
    return "critical"


def summarize_primary_storage_tier_agreements_for_forecast(
    items: list[PrimaryStorageTierAgreement],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_pending_chargeback_forecasts_from_agreement(
    items: list[PrimaryStorageTierAgreement],
) -> list[PendingChargebackForecast]:
    out: list[PendingChargebackForecast] = []
    for item in items:
        derived = new_pending_chargeback_forecast(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def project_pending_chargeback_forecast(item: PendingChargebackForecast) -> str:
    return normalize_primary_storage_tier_agreement_code(item.code)
