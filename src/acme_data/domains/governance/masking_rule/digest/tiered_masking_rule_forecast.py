"""Tiered masking rule forecasts: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class TieredMaskingRuleForecastStatus(StrEnum):
    """Where a tiered masking rule forecast is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TieredMaskingRuleForecast:
    """The record of a tiered masking rule forecast and its current status."""

    code: str
    label: str
    archived: bool
    unit: str
    column: str
    amount: float
    status: TieredMaskingRuleForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredMaskingRuleForecastStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TieredMaskingRuleForecastStatus) -> bool:
        match self.status:
            case TieredMaskingRuleForecastStatus.REQUESTED:
                return next_ == TieredMaskingRuleForecastStatus.GRANTED or next_ == TieredMaskingRuleForecastStatus.REVOKED
            case TieredMaskingRuleForecastStatus.GRANTED:
                match next_:
                    case TieredMaskingRuleForecastStatus.REVOKED | TieredMaskingRuleForecastStatus.EXPIRED:
                        return True
                return False
            case TieredMaskingRuleForecastStatus.REVOKED:
                return next_ == TieredMaskingRuleForecastStatus.EXPIRED
        return False

    def move_to(self, next_: TieredMaskingRuleForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered masking rule forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'tiered masking rule forecast'} {self.code}"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> TieredMaskingRuleForecast:
        return TieredMaskingRuleForecast(
            code=self.code,
            label=self.label,
            archived=self.archived,
            unit=self.unit,
            column=self.column,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_tiered_masking_rule_forecast(code: str, label: str) -> TieredMaskingRuleForecast:
    """Starts a tiered masking rule forecast in status requested."""
    return TieredMaskingRuleForecast(
        code=code,
        label=label,
        archived=False,
        unit="",
        column="",
        amount=0.0,
        status=TieredMaskingRuleForecastStatus.REQUESTED,
    )


class TieredMaskingRuleForecastRule(Protocol):
    """A rule a tiered masking rule forecast must pass. Check returns its problems, or none."""

    def check(self, item: TieredMaskingRuleForecast) -> list[str]: ...


@dataclass
class TieredMaskingRuleForecastUnitLengthRule:
    max_length: int

    def check(self, item: TieredMaskingRuleForecast) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredMaskingRuleForecastLabelLengthRule:
    max_length: int

    def check(self, item: TieredMaskingRuleForecast) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredMaskingRuleForecastAmountRangeRule:
    min: float
    max: float

    def check(self, item: TieredMaskingRuleForecast) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredMaskingRuleForecastValidator:
    """Runs every rule of a tiered masking rule forecast."""

    rules: list[TieredMaskingRuleForecastRule]

    def validate(self, item: TieredMaskingRuleForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredMaskingRuleForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredMaskingRuleForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_masking_rule_forecast_validator() -> TieredMaskingRuleForecastValidator:
    return TieredMaskingRuleForecastValidator(
        rules=[TieredMaskingRuleForecastUnitLengthRule(max_length=120), TieredMaskingRuleForecastLabelLengthRule(max_length=86400), TieredMaskingRuleForecastAmountRangeRule(min=0.3, max=3387.6)],
    )


class TieredMaskingRuleForecastStore(Protocol):
    """Keeps tiered masking rule forecasts by code."""

    def find(self, code: str) -> TieredMaskingRuleForecast | None: ...

    def save(self, item: TieredMaskingRuleForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredMaskingRuleForecast]: ...


@dataclass
class MemoryTieredMaskingRuleForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredMaskingRuleForecast]
    order: list[str]

    def find(self, code: str) -> TieredMaskingRuleForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredMaskingRuleForecast) -> None:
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

    def list(self) -> list[TieredMaskingRuleForecast]:
        out: list[TieredMaskingRuleForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_masking_rule_forecast_store() -> TieredMaskingRuleForecastStore:
    return MemoryTieredMaskingRuleForecastStore(items={}, order=[])


@dataclass
class CachedTieredMaskingRuleForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredMaskingRuleForecastStore
    entries: dict[str, TieredMaskingRuleForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredMaskingRuleForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredMaskingRuleForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredMaskingRuleForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredMaskingRuleForecast]:
        return self.inner.list()


def new_cached_tiered_masking_rule_forecast_store(
    inner: MemoryTieredMaskingRuleForecastStore,
    ttl: int,
    clock: Clock,
) -> TieredMaskingRuleForecastStore:
    return CachedTieredMaskingRuleForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredMaskingRuleForecastQuery:
    """Selects tiered masking rule forecasts. Empty fields match all."""

    unit: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredMaskingRuleForecast) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredMaskingRuleForecast]) -> list[TieredMaskingRuleForecast]:
        matched: list[TieredMaskingRuleForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_masking_rule_forecasts(
    store: TieredMaskingRuleForecastStore,
    query: TieredMaskingRuleForecastQuery,
) -> list[TieredMaskingRuleForecast]:
    return query.apply(store.list())


class TieredMaskingRuleForecastModifier(Protocol):
    """One step of the tiered masking rule forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredMaskingRuleForecast, value: float) -> float: ...


@dataclass
class UnitTieredMaskingRuleForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: TieredMaskingRuleForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingTieredMaskingRuleForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredMaskingRuleForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredMaskingRuleForecastAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: TieredMaskingRuleForecast, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class TieredMaskingRuleForecastEngine:
    """Runs the tiered masking rule forecast steps in order and keeps a trace of each."""

    steps: list[TieredMaskingRuleForecastModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredMaskingRuleForecast) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[TieredMaskingRuleForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_masking_rule_forecast_engine() -> TieredMaskingRuleForecastEngine:
    return TieredMaskingRuleForecastEngine(
        steps=[UnitTieredMaskingRuleForecastAdjuster(factors={"online": 1.28, "west": 0.99, "south": 1.17}), RoundingTieredMaskingRuleForecastAdjuster(step=0.05), TieredMaskingRuleForecastAmountOffsetAdjuster(weight=1.08)],
        trace=[],
        floor=3.0,
        ceiling=85933.0,
    )


@dataclass
class TieredMaskingRuleForecastView:
    """How screens and exports show a tiered masking rule forecast."""

    code: str
    label: str
    archived: str
    unit: str
    column_text: str
    amount_text: str
    status_label: str


def to_tiered_masking_rule_forecast_view(item: TieredMaskingRuleForecast) -> TieredMaskingRuleForecastView:
    return TieredMaskingRuleForecastView(
        code=item.code,
        label=item.label,
        archived=f"{item.archived}",
        unit=item.unit,
        column_text=truncate(item.column, 64),
        amount_text=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_masking_rule_forecast_views(
    items: list[TieredMaskingRuleForecast],
) -> list[TieredMaskingRuleForecastView]:
    views: list[TieredMaskingRuleForecastView] = []
    for item in items:
        views.append(to_tiered_masking_rule_forecast_view(item))
    return views


def sum_tiered_masking_rule_forecast_view(view: TieredMaskingRuleForecastView) -> float:
    parsed_amount = float(view.amount_text)
    return parsed_amount


@dataclass
class TieredMaskingRuleForecastWorkflow:
    """Moves tiered masking rule forecasts through their life cycle and keeps a journal of what it did."""

    store: TieredMaskingRuleForecastStore
    validator: TieredMaskingRuleForecastValidator
    clock: Clock
    journal: list[str]
    engine: TieredMaskingRuleForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered masking rule forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredMaskingRuleForecastStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered masking rule forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredMaskingRuleForecastStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered masking rule forecast {code} not found")
        result = self.engine.run(item)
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


def new_tiered_masking_rule_forecast_workflow(
    store: TieredMaskingRuleForecastStore,
    clock: Clock,
) -> TieredMaskingRuleForecastWorkflow:
    return TieredMaskingRuleForecastWorkflow(
        store=store,
        validator=default_tiered_masking_rule_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_masking_rule_forecast_engine(),
    )


def classify_tiered_masking_rule_forecast(score: float) -> str:
    """Names the band a tiered masking rule forecast score falls in."""
    if score < 51.4:
        return "critical"
    if score < 52.6:
        return "medium"
    return "ok"


def tiered_masking_rule_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
