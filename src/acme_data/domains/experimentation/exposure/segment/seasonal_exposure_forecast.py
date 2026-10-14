"""Seasonal exposure forecasts: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.override_item.legacy_experiment_metric import (
    legacy_experiment_metric_weight,
)
from acme_data.domains.experimentation.experiment.override_item.regional_experiment_variance import (
    RegionalExperimentVariance,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalExposureForecastStatus(StrEnum):
    """Where a seasonal exposure forecast is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class SeasonalExposureForecast:
    """A seasonal exposure forecast. Its code is unique within a tenant."""

    code: str
    label: str
    reviewer: str
    name: str
    column: str
    archived: bool
    currency: str
    visible: bool
    row_count: int
    status: SeasonalExposureForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalExposureForecastStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: SeasonalExposureForecastStatus) -> bool:
        match self.status:
            case SeasonalExposureForecastStatus.PLANNED:
                match next_:
                    case SeasonalExposureForecastStatus.SCHEDULED | SeasonalExposureForecastStatus.CANCELLED:
                        return True
                return False
            case SeasonalExposureForecastStatus.SCHEDULED:
                return next_ == SeasonalExposureForecastStatus.COMPLETED
            case SeasonalExposureForecastStatus.IN_PROGRESS:
                match next_:
                    case SeasonalExposureForecastStatus.COMPLETED | SeasonalExposureForecastStatus.CANCELLED:
                        return True
                return False
            case SeasonalExposureForecastStatus.COMPLETED:
                return next_ == SeasonalExposureForecastStatus.CANCELLED
        return False

    def move_to(self, next_: SeasonalExposureForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal exposure forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'seasonal exposure forecast'} {self.code}"

    def measured_value(self) -> float:
        return float(self.row_count)

    def copy(self) -> SeasonalExposureForecast:
        return SeasonalExposureForecast(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            name=self.name,
            column=self.column,
            archived=self.archived,
            currency=self.currency,
            visible=self.visible,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_seasonal_exposure_forecast(code: str, label: str) -> SeasonalExposureForecast:
    """Starts a seasonal exposure forecast in status planned."""
    return SeasonalExposureForecast(
        code=code,
        label=label,
        reviewer="",
        name="",
        column="",
        archived=False,
        currency="",
        visible=False,
        row_count=0,
        status=SeasonalExposureForecastStatus.PLANNED,
    )


class SeasonalExposureForecastRule(Protocol):
    """A rule a seasonal exposure forecast must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalExposureForecast) -> list[str]: ...


@dataclass
class SeasonalExposureForecastRequiredCodeRule:
    message: str

    def check(self, item: SeasonalExposureForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalExposureForecastArchivedGuardRule:
    limit: int

    def check(self, item: SeasonalExposureForecast) -> list[str]:
        if item.archived and item.row_count > self.limit:
            return [f"row count {item.row_count} exceeds {self.limit} while archived"]
        return []


@dataclass
class SeasonalExposureForecastAllowedColumnRule:
    allowed: list[str]

    def check(self, item: SeasonalExposureForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is stale"]
        return []


@dataclass
class SeasonalExposureForecastRequiredNameRule:
    message: str

    def check(self, item: SeasonalExposureForecast) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalExposureForecastValidator:
    """Runs every rule of a seasonal exposure forecast."""

    rules: list[SeasonalExposureForecastRule]

    def validate(self, item: SeasonalExposureForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalExposureForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalExposureForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_exposure_forecast_validator() -> SeasonalExposureForecastValidator:
    return SeasonalExposureForecastValidator(
        rules=[SeasonalExposureForecastRequiredCodeRule(message="seasonal exposure forecast needs an entry"), SeasonalExposureForecastArchivedGuardRule(limit=120), SeasonalExposureForecastAllowedColumnRule(allowed=[]), SeasonalExposureForecastRequiredNameRule(message="seasonal exposure forecast needs this field")],
    )


class SeasonalExposureForecastStore(Protocol):
    """Keeps seasonal exposure forecasts by code."""

    def find(self, code: str) -> SeasonalExposureForecast | None: ...

    def save(self, item: SeasonalExposureForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalExposureForecast]: ...


@dataclass
class MemorySeasonalExposureForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalExposureForecast]
    order: list[str]

    def find(self, code: str) -> SeasonalExposureForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalExposureForecast) -> None:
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

    def list(self) -> list[SeasonalExposureForecast]:
        out: list[SeasonalExposureForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_exposure_forecast_store() -> SeasonalExposureForecastStore:
    return MemorySeasonalExposureForecastStore(items={}, order=[])


@dataclass
class CachedSeasonalExposureForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalExposureForecastStore
    entries: dict[str, SeasonalExposureForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalExposureForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalExposureForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalExposureForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalExposureForecast]:
        return self.inner.list()


def new_cached_seasonal_exposure_forecast_store(
    inner: MemorySeasonalExposureForecastStore,
    ttl: int,
    clock: Clock,
) -> SeasonalExposureForecastStore:
    return CachedSeasonalExposureForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalExposureForecastQuery:
    """Selects seasonal exposure forecasts. Empty fields match all."""

    label: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalExposureForecast) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalExposureForecast]) -> list[SeasonalExposureForecast]:
        matched: list[SeasonalExposureForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_exposure_forecasts(
    store: SeasonalExposureForecastStore,
    query: SeasonalExposureForecastQuery,
) -> list[SeasonalExposureForecast]:
    return query.apply(store.list())


class SeasonalExposureForecastFactor(Protocol):
    """One step of the seasonal exposure forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalExposureForecast, value: float) -> float: ...


@dataclass
class CapSeasonalExposureForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalExposureForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumSeasonalExposureForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalExposureForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentSeasonalExposureForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalExposureForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelSeasonalExposureForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: SeasonalExposureForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedSeasonalExposureForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalExposureForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingSeasonalExposureForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalExposureForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SeasonalExposureForecastEngine:
    """Runs the seasonal exposure forecast steps in order and keeps a trace of each."""

    steps: list[SeasonalExposureForecastFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SeasonalExposureForecast) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalExposureForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_seasonal_exposure_forecast_engine(flags: Registry) -> SeasonalExposureForecastEngine:
    return SeasonalExposureForecastEngine(
        steps=[CapSeasonalExposureForecastAdjuster(cap=34281.0), MinimumSeasonalExposureForecastAdjuster(minimum=14.3), PercentSeasonalExposureForecastAdjuster(percent=-4.2), LabelSeasonalExposureForecastAdjuster(factors={"south": 1.2, "west": 1.35}), FlaggedSeasonalExposureForecastAdjuster(flags=flags, flag="seasonal-exposure-forecast-scheduled", percent=4.0), RoundingSeasonalExposureForecastAdjuster(step=0.05)],
        trace=[],
        floor=0.2,
        ceiling=28433.4,
    )


@dataclass
class SeasonalExposureForecastReport:
    """Totals of seasonal exposure forecasts by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_seasonal_exposure_forecast_report(
    title: str,
    items: list[SeasonalExposureForecast],
    clock: Clock,
) -> SeasonalExposureForecastReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalExposureForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalExposureForecastDesk:
    """Moves seasonal exposure forecasts through their life cycle and keeps a journal of what it did."""

    store: SeasonalExposureForecastStore
    validator: SeasonalExposureForecastValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalExposureForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal exposure forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalExposureForecastStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal exposure forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalExposureForecastStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal exposure forecast {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_seasonal_exposure_forecast_desk(
    store: SeasonalExposureForecastStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalExposureForecastDesk:
    return SeasonalExposureForecastDesk(
        store=store,
        validator=default_seasonal_exposure_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_exposure_forecast_engine(flags),
    )


def seasonal_exposure_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.42
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_seasonal_exposure_forecast(score: float) -> str:
    """Names the band a seasonal exposure forecast score falls in."""
    if score < 48.5:
        return "high"
    if score < 54.3:
        return "medium"
    if score < 68.4:
        return "minimal"
    return "watch"


def seasonal_exposure_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 3703.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 3703.0:
            break
        spent += amount
        accepted += 1
    return accepted


def seasonal_exposure_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def summarize_regional_experiment_variances_for_forecast(
    items: list[RegionalExperimentVariance],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_seasonal_exposure_forecasts_from_variance(
    items: list[RegionalExperimentVariance],
) -> list[SeasonalExposureForecast]:
    out: list[SeasonalExposureForecast] = []
    for item in items:
        derived = new_seasonal_exposure_forecast(item.code + "-plan", item.label())
        out.append(derived)
    return out


def resolve_seasonal_exposure_forecast(item: SeasonalExposureForecast) -> float:
    return legacy_experiment_metric_weight(3, True)
