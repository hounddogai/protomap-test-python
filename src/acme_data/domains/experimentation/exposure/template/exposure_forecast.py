"""Exposure forecasts: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExposureForecastStatus(StrEnum):
    """Where a exposure forecast is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ExposureForecast:
    """One exposure forecast, with what the planners need to act on it."""

    code: str
    label: str
    locale: str
    maximum: float
    checksum: str
    partition: str
    status: ExposureForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureForecastStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ExposureForecastStatus) -> bool:
        match self.status:
            case ExposureForecastStatus.IDLE:
                match next_:
                    case ExposureForecastStatus.WARMING | ExposureForecastStatus.DRAINING:
                        return True
                return False
            case ExposureForecastStatus.WARMING:
                return next_ == ExposureForecastStatus.READY
            case ExposureForecastStatus.READY:
                return next_ == ExposureForecastStatus.DRAINING or next_ == ExposureForecastStatus.STOPPED
            case ExposureForecastStatus.DRAINING:
                return next_ == ExposureForecastStatus.STOPPED
        return False

    def move_to(self, next_: ExposureForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return self.maximum

    def copy(self) -> ExposureForecast:
        return ExposureForecast(
            code=self.code,
            label=self.label,
            locale=self.locale,
            maximum=self.maximum,
            checksum=self.checksum,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_exposure_forecast(code: str, label: str) -> ExposureForecast:
    """Starts a exposure forecast in status idle."""
    return ExposureForecast(
        code=code,
        label=label,
        locale="",
        maximum=0.0,
        checksum="",
        partition="",
        status=ExposureForecastStatus.IDLE,
    )


class ExposureForecastRule(Protocol):
    """A rule a exposure forecast must pass. Check returns its problems, or none."""

    def check(self, item: ExposureForecast) -> list[str]: ...


@dataclass
class ExposureForecastCodeLengthRule:
    max_length: int

    def check(self, item: ExposureForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureForecastRequiredChecksumRule:
    message: str

    def check(self, item: ExposureForecast) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class ExposureForecastLabelLengthRule:
    max_length: int

    def check(self, item: ExposureForecast) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureForecastValidator:
    """Runs every rule of a exposure forecast."""

    rules: list[ExposureForecastRule]

    def validate(self, item: ExposureForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExposureForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExposureForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_exposure_forecast_validator() -> ExposureForecastValidator:
    return ExposureForecastValidator(
        rules=[ExposureForecastCodeLengthRule(max_length=86400), ExposureForecastRequiredChecksumRule(message="exposure forecast needs an entry"), ExposureForecastLabelLengthRule(max_length=1000)],
    )


class ExposureForecastStore(Protocol):
    """Keeps exposure forecasts by code."""

    def find(self, code: str) -> ExposureForecast | None: ...

    def save(self, item: ExposureForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExposureForecast]: ...


@dataclass
class MemoryExposureForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExposureForecast]
    order: list[str]

    def find(self, code: str) -> ExposureForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExposureForecast) -> None:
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

    def list(self) -> list[ExposureForecast]:
        out: list[ExposureForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_exposure_forecast_store() -> ExposureForecastStore:
    return MemoryExposureForecastStore(items={}, order=[])


@dataclass
class CachedExposureForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExposureForecastStore
    entries: dict[str, ExposureForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExposureForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExposureForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExposureForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExposureForecast]:
        return self.inner.list()


def new_cached_exposure_forecast_store(
    inner: MemoryExposureForecastStore,
    ttl: int,
    clock: Clock,
) -> ExposureForecastStore:
    return CachedExposureForecastStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExposureForecastQuery:
    """Selects exposure forecasts. Empty fields match all."""

    locale: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExposureForecast) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExposureForecast]) -> list[ExposureForecast]:
        matched: list[ExposureForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_exposure_forecasts(store: ExposureForecastStore, query: ExposureForecastQuery) -> list[ExposureForecast]:
    return query.apply(store.list())


class ExposureForecastAdjuster(Protocol):
    """One step of the exposure forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExposureForecast, value: float) -> float: ...


@dataclass
class ExposureForecastMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: ExposureForecast, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class RoundingExposureForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExposureForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredExposureForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExposureForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedExposureForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExposureForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LocaleExposureForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: ExposureForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumExposureForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExposureForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ExposureForecastEngine:
    """Runs the exposure forecast steps in order and keeps a trace of each."""

    steps: list[ExposureForecastAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ExposureForecast) -> float:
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

    def evaluate_all(self, items: list[ExposureForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_exposure_forecast_engine(flags: Registry) -> ExposureForecastEngine:
    return ExposureForecastEngine(
        steps=[ExposureForecastMaximumOffsetAdjuster(weight=0.16), RoundingExposureForecastAdjuster(step=5.0), TieredExposureForecastAdjuster(bounds=[1098.0, 2847.0, 3858.0, 5491.0], rates=[0.84, 0.91, 0.85, 1.12]), FlaggedExposureForecastAdjuster(flags=flags, flag="exposure-forecast-manual", percent=-8.2), LocaleExposureForecastAdjuster(factors={"south": 0.97, "online": 0.99}), MinimumExposureForecastAdjuster(minimum=8.5)],
        trace=[],
        floor=3.2,
        ceiling=20810.6,
    )


@dataclass
class ExposureForecastReport:
    """Totals of exposure forecasts by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_exposure_forecast_report(
    title: str,
    items: list[ExposureForecast],
    clock: Clock,
) -> ExposureForecastReport:
    groups: dict[str, list[ExposureForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExposureForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ExposureForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def exposure_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 32401.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 32401.0:
            break
        spent += amount
        accepted += 1
    return accepted


def exposure_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def probe_exposure_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("exposure-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
