"""Chargeback forecasts: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ChargebackForecastStatus(StrEnum):
    """Where a chargeback forecast is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ChargebackForecast:
    """A chargeback forecast as the chargeback team keeps it."""

    code: str
    label: str
    cost: float
    unit: str
    attributes: dict[str, str]
    freshness_hours: int
    ratio: float
    sequence: int
    locale: str
    country: str
    grace_days: int
    status: ChargebackForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackForecastStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ChargebackForecastStatus) -> bool:
        match self.status:
            case ChargebackForecastStatus.OPEN:
                return next_ == ChargebackForecastStatus.IN_REVIEW or next_ == ChargebackForecastStatus.RESOLVED
            case ChargebackForecastStatus.IN_REVIEW:
                match next_:
                    case ChargebackForecastStatus.REOPENED:
                        return True
                return False
            case ChargebackForecastStatus.RESOLVED:
                return next_ == ChargebackForecastStatus.REOPENED or next_ == ChargebackForecastStatus.ARCHIVED
            case ChargebackForecastStatus.REOPENED:
                return next_ == ChargebackForecastStatus.ARCHIVED
        return False

    def move_to(self, next_: ChargebackForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'chargeback forecast'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_total(self) -> float:
        return round(float(self.sequence) * self.cost, 2)

    def copy(self) -> ChargebackForecast:
        return ChargebackForecast(
            code=self.code,
            label=self.label,
            cost=self.cost,
            unit=self.unit,
            attributes=self.attributes,
            freshness_hours=self.freshness_hours,
            ratio=self.ratio,
            sequence=self.sequence,
            locale=self.locale,
            country=self.country,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_chargeback_forecast(code: str, label: str) -> ChargebackForecast:
    """Starts a chargeback forecast in status open."""
    return ChargebackForecast(
        code=code,
        label=label,
        cost=0.0,
        unit="",
        attributes={},
        freshness_hours=0,
        ratio=0.0,
        sequence=0,
        locale="",
        country="",
        grace_days=0,
        status=ChargebackForecastStatus.OPEN,
    )


class ChargebackForecastRule(Protocol):
    """A rule a chargeback forecast must pass. Check returns its problems, or none."""

    def check(self, item: ChargebackForecast) -> list[str]: ...


@dataclass
class ChargebackForecastSequenceRangeRule:
    min: int
    max: int

    def check(self, item: ChargebackForecast) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class ChargebackForecastCodeLengthRule:
    max_length: int

    def check(self, item: ChargebackForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackForecastRatioRangeRule:
    min: float
    max: float

    def check(self, item: ChargebackForecast) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class ChargebackForecastRequiredUnitRule:
    message: str

    def check(self, item: ChargebackForecast) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackForecastCodePrefixRule:
    prefix: str

    def check(self, item: ChargebackForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ChargebackForecastRequiredLocaleRule:
    message: str

    def check(self, item: ChargebackForecast) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackForecastValidator:
    """Runs every rule of a chargeback forecast."""

    rules: list[ChargebackForecastRule]

    def validate(self, item: ChargebackForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ChargebackForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ChargebackForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_chargeback_forecast_validator() -> ChargebackForecastValidator:
    return ChargebackForecastValidator(
        rules=[ChargebackForecastSequenceRangeRule(min=32, max=1000), ChargebackForecastCodeLengthRule(max_length=32), ChargebackForecastRatioRangeRule(min=7.9, max=3358.6), ChargebackForecastRequiredUnitRule(message="chargeback forecast needs this field"), ChargebackForecastCodePrefixRule(prefix="OPS"), ChargebackForecastRequiredLocaleRule(message="chargeback forecast needs a value")],
    )


class ChargebackForecastStore(Protocol):
    """Keeps chargeback forecasts by code."""

    def find(self, code: str) -> ChargebackForecast | None: ...

    def save(self, item: ChargebackForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ChargebackForecast]: ...


@dataclass
class MemoryChargebackForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ChargebackForecast]
    order: list[str]

    def find(self, code: str) -> ChargebackForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ChargebackForecast) -> None:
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

    def list(self) -> list[ChargebackForecast]:
        out: list[ChargebackForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_chargeback_forecast_store() -> ChargebackForecastStore:
    return MemoryChargebackForecastStore(items={}, order=[])


@dataclass
class CachedChargebackForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryChargebackForecastStore
    entries: dict[str, ChargebackForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ChargebackForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ChargebackForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ChargebackForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ChargebackForecast]:
        return self.inner.list()


def new_cached_chargeback_forecast_store(
    inner: MemoryChargebackForecastStore,
    ttl: int,
    clock: Clock,
) -> ChargebackForecastStore:
    return CachedChargebackForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ChargebackForecastQuery:
    """Selects chargeback forecasts. Empty fields match all."""

    unit: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: ChargebackForecast) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ChargebackForecast]) -> list[ChargebackForecast]:
        matched: list[ChargebackForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_chargeback_forecasts(
    store: ChargebackForecastStore,
    query: ChargebackForecastQuery,
) -> list[ChargebackForecast]:
    return query.apply(store.list())


class ChargebackForecastFactor(Protocol):
    """One step of the chargeback forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ChargebackForecast, value: float) -> float: ...


@dataclass
class TieredChargebackForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ChargebackForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingChargebackForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ChargebackForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ChargebackForecastCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: ChargebackForecast, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class ChargebackForecastEngine:
    """Runs the chargeback forecast steps in order and keeps a trace of each."""

    steps: list[ChargebackForecastFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ChargebackForecast) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ChargebackForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_chargeback_forecast_engine() -> ChargebackForecastEngine:
    return ChargebackForecastEngine(
        steps=[TieredChargebackForecastAdjuster(bounds=[1213.0, 1815.0, 3750.0, 6656.0], rates=[0.99, 1.11, 0.88, 0.99]), RoundingChargebackForecastAdjuster(step=0.1), ChargebackForecastCostOffsetAdjuster(weight=0.43)],
        trace=[],
        floor=2.5,
        ceiling=82058.3,
    )


@dataclass
class ChargebackForecastReport:
    """Totals of chargeback forecasts by unit."""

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


def build_chargeback_forecast_report(
    title: str,
    items: list[ChargebackForecast],
    clock: Clock,
) -> ChargebackForecastReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return ChargebackForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ChargebackForecastCoordinator:
    """Moves chargeback forecasts through their life cycle and keeps a journal of what it did."""

    store: ChargebackForecastStore
    validator: ChargebackForecastValidator
    clock: Clock
    journal: list[str]
    engine: ChargebackForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(ChargebackForecastStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ChargebackForecastStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback forecast {code} not found")
        result = self.engine.run(item)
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


def new_chargeback_forecast_coordinator(
    store: ChargebackForecastStore,
    clock: Clock,
) -> ChargebackForecastCoordinator:
    return ChargebackForecastCoordinator(
        store=store,
        validator=default_chargeback_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_chargeback_forecast_engine(),
    )


def probe_chargeback_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("chargeback-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_chargeback_forecast(score: float) -> str:
    """Names the band a chargeback forecast score falls in."""
    if score < 42.1:
        return "critical"
    if score < 65.5:
        return "medium"
    return "watch"
