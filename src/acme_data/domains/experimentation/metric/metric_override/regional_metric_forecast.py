"""Regional metric forecasts: the record, its validation rules, stores, calculation, views, reports, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.threshold.batched_experiment_notice import (
    normalize_batched_experiment_notice_code,
)
from acme_data.domains.experimentation.experiment.threshold.scheduled_experiment_estimate import (
    ScheduledExperimentEstimate,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalMetricForecastStatus(StrEnum):
    """Where a regional metric forecast is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RegionalMetricForecast:
    """A regional metric forecast as the metric team keeps it."""

    code: str
    label: str
    weight: float
    summary: str
    margin: float
    watermark: int
    rate: float
    name: str
    checksum: str
    ceiling: float
    locale: str
    status: RegionalMetricForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalMetricForecastStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RegionalMetricForecastStatus) -> bool:
        match self.status:
            case RegionalMetricForecastStatus.DRAFT:
                return next_ == RegionalMetricForecastStatus.SUSPENDED or next_ == RegionalMetricForecastStatus.CLOSED
            case RegionalMetricForecastStatus.PENDING:
                return next_ == RegionalMetricForecastStatus.ACTIVE or next_ == RegionalMetricForecastStatus.SUSPENDED
            case RegionalMetricForecastStatus.ACTIVE:
                match next_:
                    case RegionalMetricForecastStatus.CLOSED:
                        return True
                return False
            case RegionalMetricForecastStatus.SUSPENDED:
                return next_ == RegionalMetricForecastStatus.CLOSED
        return False

    def move_to(self, next_: RegionalMetricForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional metric forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'regional metric forecast'} {self.code}"

    def weighted_load(self) -> float:
        return round(self.margin - self.weight, 2)

    def copy(self) -> RegionalMetricForecast:
        return RegionalMetricForecast(
            code=self.code,
            label=self.label,
            weight=self.weight,
            summary=self.summary,
            margin=self.margin,
            watermark=self.watermark,
            rate=self.rate,
            name=self.name,
            checksum=self.checksum,
            ceiling=self.ceiling,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_regional_metric_forecast(code: str, label: str) -> RegionalMetricForecast:
    """Starts a regional metric forecast in status draft."""
    return RegionalMetricForecast(
        code=code,
        label=label,
        weight=0.0,
        summary="",
        margin=0.0,
        watermark=0,
        rate=0.0,
        name="",
        checksum="",
        ceiling=0.0,
        locale="",
        status=RegionalMetricForecastStatus.DRAFT,
    )


class RegionalMetricForecastRule(Protocol):
    """A rule a regional metric forecast must pass. Check returns its problems, or none."""

    def check(self, item: RegionalMetricForecast) -> list[str]: ...


@dataclass
class RegionalMetricForecastMarginRangeRule:
    min: float
    max: float

    def check(self, item: RegionalMetricForecast) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalMetricForecastRequiredSummaryRule:
    message: str

    def check(self, item: RegionalMetricForecast) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalMetricForecastCodePrefixRule:
    prefix: str

    def check(self, item: RegionalMetricForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalMetricForecastRateRangeRule:
    min: float
    max: float

    def check(self, item: RegionalMetricForecast) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalMetricForecastRequiredLabelRule:
    message: str

    def check(self, item: RegionalMetricForecast) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalMetricForecastNameLengthRule:
    max_length: int

    def check(self, item: RegionalMetricForecast) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalMetricForecastValidator:
    """Runs every rule of a regional metric forecast."""

    rules: list[RegionalMetricForecastRule]

    def validate(self, item: RegionalMetricForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalMetricForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalMetricForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_metric_forecast_validator() -> RegionalMetricForecastValidator:
    return RegionalMetricForecastValidator(
        rules=[RegionalMetricForecastMarginRangeRule(min=0.9, max=4248.3), RegionalMetricForecastRequiredSummaryRule(message="regional metric forecast needs an entry"), RegionalMetricForecastCodePrefixRule(prefix="Q"), RegionalMetricForecastRateRangeRule(min=5.2, max=330.9), RegionalMetricForecastRequiredLabelRule(message="regional metric forecast needs a value"), RegionalMetricForecastNameLengthRule(max_length=32)],
    )


class RegionalMetricForecastStore(Protocol):
    """Keeps regional metric forecasts by code."""

    def find(self, code: str) -> RegionalMetricForecast | None: ...

    def save(self, item: RegionalMetricForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalMetricForecast]: ...


@dataclass
class MemoryRegionalMetricForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalMetricForecast]
    order: list[str]

    def find(self, code: str) -> RegionalMetricForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalMetricForecast) -> None:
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

    def list(self) -> list[RegionalMetricForecast]:
        out: list[RegionalMetricForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_metric_forecast_store() -> RegionalMetricForecastStore:
    return MemoryRegionalMetricForecastStore(items={}, order=[])


@dataclass
class CachedRegionalMetricForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalMetricForecastStore
    entries: dict[str, RegionalMetricForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalMetricForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalMetricForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalMetricForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalMetricForecast]:
        return self.inner.list()


def new_cached_regional_metric_forecast_store(
    inner: MemoryRegionalMetricForecastStore,
    ttl: int,
    clock: Clock,
) -> RegionalMetricForecastStore:
    return CachedRegionalMetricForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalMetricForecastQuery:
    """Selects regional metric forecasts. Empty fields match all."""

    locale: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalMetricForecast) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalMetricForecast]) -> list[RegionalMetricForecast]:
        matched: list[RegionalMetricForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_metric_forecasts(
    store: RegionalMetricForecastStore,
    query: RegionalMetricForecastQuery,
) -> list[RegionalMetricForecast]:
    return query.apply(store.list())


class RegionalMetricForecastStep(Protocol):
    """One step of the regional metric forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalMetricForecast, value: float) -> float: ...


@dataclass
class TieredRegionalMetricForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalMetricForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedRegionalMetricForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalMetricForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentRegionalMetricForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalMetricForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LocaleRegionalMetricForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: RegionalMetricForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RegionalMetricForecastEngine:
    """Runs the regional metric forecast steps in order and keeps a trace of each."""

    steps: list[RegionalMetricForecastStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RegionalMetricForecast) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalMetricForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_regional_metric_forecast_engine(flags: Registry) -> RegionalMetricForecastEngine:
    return RegionalMetricForecastEngine(
        steps=[TieredRegionalMetricForecastAdjuster(bounds=[647.0, 1289.0, 7595.0], rates=[1.01, 1.15, 0.96]), FlaggedRegionalMetricForecastAdjuster(flags=flags, flag="regional-metric-forecast-fallback", percent=-7.8), PercentRegionalMetricForecastAdjuster(percent=17.5), LocaleRegionalMetricForecastAdjuster(factors={"north": 0.79})],
        trace=[],
        floor=2.9,
        ceiling=20459.1,
    )


@dataclass
class RegionalMetricForecastView:
    """How screens and exports show a regional metric forecast."""

    code_text: str
    label_text: str
    weight: str
    summary: str
    margin: str
    watermark: str
    rate_text: str
    name: str
    checksum: str
    ceiling: str
    locale: str
    status_label: str


def to_regional_metric_forecast_view(item: RegionalMetricForecast) -> RegionalMetricForecastView:
    return RegionalMetricForecastView(
        code_text=item.code,
        label_text=item.label,
        weight=format(item.weight, ".2f"),
        summary=item.summary,
        margin=format(item.margin, ".2f"),
        watermark=str(item.watermark),
        rate_text=format(item.rate, ".2f"),
        name=truncate(item.name, 40),
        checksum=item.checksum,
        ceiling=format(item.ceiling, ".2f"),
        locale=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_regional_metric_forecast_views(items: list[RegionalMetricForecast]) -> list[RegionalMetricForecastView]:
    views: list[RegionalMetricForecastView] = []
    for item in items:
        views.append(to_regional_metric_forecast_view(item))
    return views


def sum_regional_metric_forecast_view(view: RegionalMetricForecastView) -> float:
    parsed_weight = float(view.weight)
    parsed_margin = float(view.margin)
    parsed_watermark = int(view.watermark)
    return parsed_weight + parsed_margin + float(parsed_watermark)


@dataclass
class RegionalMetricForecastReport:
    """Totals of regional metric forecasts by locale."""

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


def build_regional_metric_forecast_report(
    title: str,
    items: list[RegionalMetricForecast],
    clock: Clock,
) -> RegionalMetricForecastReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return RegionalMetricForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_regional_metric_forecast_code(code: str) -> str:
    """Puts a regional metric forecast code in its canonical RMF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RMF-"):
        return clean
    return f"RMF-{clean.replace(' ', '-')}"


def merge_regional_metric_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_scheduled_experiment_estimates_for_forecast(
    items: list[ScheduledExperimentEstimate],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_regional_metric_forecasts_from_estimate(
    items: list[ScheduledExperimentEstimate],
) -> list[RegionalMetricForecast]:
    out: list[RegionalMetricForecast] = []
    for item in items:
        derived = new_regional_metric_forecast(item.code + "-next", item.label())
        out.append(derived)
    return out


def reconcile_regional_metric_forecast(item: RegionalMetricForecast) -> str:
    return normalize_batched_experiment_notice_code(item.code)
