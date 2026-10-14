"""Default guardrail forecasts: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.mapping.batched_guardrail_mapping import (
    BatchedGuardrailMapping,
    normalize_batched_guardrail_mapping_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class DefaultGuardrailForecastStatus(StrEnum):
    """Where a default guardrail forecast is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultGuardrailForecast:
    """One default guardrail forecast, with what the planners need to act on it."""

    code: str
    label: str
    floor_value: float
    updated_at: int
    accuracy: float
    schema_version: int
    title: str
    bytes_scanned: int
    status: DefaultGuardrailForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultGuardrailForecastStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultGuardrailForecastStatus) -> bool:
        match self.status:
            case DefaultGuardrailForecastStatus.REQUESTED:
                match next_:
                    case DefaultGuardrailForecastStatus.EXPIRED:
                        return True
                return False
            case DefaultGuardrailForecastStatus.GRANTED:
                return next_ == DefaultGuardrailForecastStatus.REVOKED or next_ == DefaultGuardrailForecastStatus.EXPIRED
            case DefaultGuardrailForecastStatus.REVOKED:
                return next_ == DefaultGuardrailForecastStatus.EXPIRED
        return False

    def move_to(self, next_: DefaultGuardrailForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default guardrail forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_exposure(self) -> float:
        return round(float(self.schema_version) - float(self.bytes_scanned), 2)

    def copy(self) -> DefaultGuardrailForecast:
        return DefaultGuardrailForecast(
            code=self.code,
            label=self.label,
            floor_value=self.floor_value,
            updated_at=self.updated_at,
            accuracy=self.accuracy,
            schema_version=self.schema_version,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_guardrail_forecast(code: str, label: str) -> DefaultGuardrailForecast:
    """Starts a default guardrail forecast in status requested."""
    return DefaultGuardrailForecast(
        code=code,
        label=label,
        floor_value=0.0,
        updated_at=0,
        accuracy=0.0,
        schema_version=0,
        title="",
        bytes_scanned=0,
        status=DefaultGuardrailForecastStatus.REQUESTED,
    )


class DefaultGuardrailForecastRule(Protocol):
    """A rule a default guardrail forecast must pass. Check returns its problems, or none."""

    def check(self, item: DefaultGuardrailForecast) -> list[str]: ...


@dataclass
class DefaultGuardrailForecastRequiredTitleRule:
    message: str

    def check(self, item: DefaultGuardrailForecast) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultGuardrailForecastUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: DefaultGuardrailForecast) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class DefaultGuardrailForecastRequiredCodeRule:
    message: str

    def check(self, item: DefaultGuardrailForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultGuardrailForecastValidator:
    """Runs every rule of a default guardrail forecast."""

    rules: list[DefaultGuardrailForecastRule]

    def validate(self, item: DefaultGuardrailForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultGuardrailForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultGuardrailForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_guardrail_forecast_validator() -> DefaultGuardrailForecastValidator:
    return DefaultGuardrailForecastValidator(
        rules=[DefaultGuardrailForecastRequiredTitleRule(message="default guardrail forecast needs this field"), DefaultGuardrailForecastUpdatedAtRangeRule(min=255, max=86400), DefaultGuardrailForecastRequiredCodeRule(message="default guardrail forecast needs this field")],
    )


class DefaultGuardrailForecastStore(Protocol):
    """Keeps default guardrail forecasts by code."""

    def find(self, code: str) -> DefaultGuardrailForecast | None: ...

    def save(self, item: DefaultGuardrailForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultGuardrailForecast]: ...


@dataclass
class MemoryDefaultGuardrailForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultGuardrailForecast]
    order: list[str]

    def find(self, code: str) -> DefaultGuardrailForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultGuardrailForecast) -> None:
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

    def list(self) -> list[DefaultGuardrailForecast]:
        out: list[DefaultGuardrailForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_guardrail_forecast_store() -> DefaultGuardrailForecastStore:
    return MemoryDefaultGuardrailForecastStore(items={}, order=[])


@dataclass
class CachedDefaultGuardrailForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultGuardrailForecastStore
    entries: dict[str, DefaultGuardrailForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultGuardrailForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultGuardrailForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultGuardrailForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultGuardrailForecast]:
        return self.inner.list()


def new_cached_default_guardrail_forecast_store(
    inner: MemoryDefaultGuardrailForecastStore,
    ttl: int,
    clock: Clock,
) -> DefaultGuardrailForecastStore:
    return CachedDefaultGuardrailForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultGuardrailForecastQuery:
    """Selects default guardrail forecasts. Empty fields match all."""

    label: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultGuardrailForecast) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultGuardrailForecast]) -> list[DefaultGuardrailForecast]:
        matched: list[DefaultGuardrailForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_guardrail_forecasts(
    store: DefaultGuardrailForecastStore,
    query: DefaultGuardrailForecastQuery,
) -> list[DefaultGuardrailForecast]:
    return query.apply(store.list())


class DefaultGuardrailForecastModifier(Protocol):
    """One step of the default guardrail forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultGuardrailForecast, value: float) -> float: ...


@dataclass
class FlaggedDefaultGuardrailForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultGuardrailForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDefaultGuardrailForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultGuardrailForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelDefaultGuardrailForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: DefaultGuardrailForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingDefaultGuardrailForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultGuardrailForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DefaultGuardrailForecastUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: DefaultGuardrailForecast, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class TieredDefaultGuardrailForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultGuardrailForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DefaultGuardrailForecastEngine:
    """Runs the default guardrail forecast steps in order and keeps a trace of each."""

    steps: list[DefaultGuardrailForecastModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultGuardrailForecast) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[DefaultGuardrailForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_guardrail_forecast_engine(flags: Registry) -> DefaultGuardrailForecastEngine:
    return DefaultGuardrailForecastEngine(
        steps=[FlaggedDefaultGuardrailForecastAdjuster(flags=flags, flag="default-guardrail-forecast-seasonal", percent=-8.2), CapDefaultGuardrailForecastAdjuster(cap=34350.0), LabelDefaultGuardrailForecastAdjuster(factors={"online": 1.25}), RoundingDefaultGuardrailForecastAdjuster(step=0.1), DefaultGuardrailForecastUpdatedAtOffsetAdjuster(weight=1.86), TieredDefaultGuardrailForecastAdjuster(bounds=[170.0, 8892.0], rates=[0.83, 0.87])],
        trace=[],
        floor=2.3,
        ceiling=59139.9,
    )


@dataclass
class DefaultGuardrailForecastManager:
    """Moves default guardrail forecasts through their life cycle and keeps a journal of what it did."""

    store: DefaultGuardrailForecastStore
    validator: DefaultGuardrailForecastValidator
    clock: Clock
    journal: list[str]
    engine: DefaultGuardrailForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default guardrail forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultGuardrailForecastStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default guardrail forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultGuardrailForecastStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default guardrail forecast {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_default_guardrail_forecast_manager(
    store: DefaultGuardrailForecastStore,
    clock: Clock,
    flags: Registry,
) -> DefaultGuardrailForecastManager:
    return DefaultGuardrailForecastManager(
        store=store,
        validator=default_default_guardrail_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_default_guardrail_forecast_engine(flags),
    )


def default_guardrail_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.43
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_default_guardrail_forecast_code(code: str) -> str:
    """Puts a default guardrail forecast code in its canonical DGF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DGF-"):
        return clean
    return f"DGF-{clean.replace(' ', '-')}"


def summarize_batched_guardrail_mappings_for_forecast(items: list[BatchedGuardrailMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_default_guardrail_forecasts_from_mapping(
    items: list[BatchedGuardrailMapping],
) -> list[DefaultGuardrailForecast]:
    out: list[DefaultGuardrailForecast] = []
    for item in items:
        derived = new_default_guardrail_forecast(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def compute_default_guardrail_forecast(item: DefaultGuardrailForecast) -> str:
    return normalize_batched_guardrail_mapping_code(item.code)
