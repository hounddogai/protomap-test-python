"""Default metric forecasts: the record, its validation rules, stores, calculation, views, reports, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.tier.analysis_allocation import analysis_allocation_weight
from acme_data.domains.experimentation.analysis.tier.primary_analysis_segment import PrimaryAnalysisSegment
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultMetricForecastStatus(StrEnum):
    """Where a default metric forecast is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DefaultMetricForecast:
    """A default metric forecast. Its code is unique within a tenant."""

    code: str
    label: str
    drift: float
    dataset_id: str
    limit: int
    tags: list[str]
    name: str
    grace_days: int
    discount: float
    status: DefaultMetricForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultMetricForecastStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DefaultMetricForecastStatus) -> bool:
        match self.status:
            case DefaultMetricForecastStatus.DRAFT:
                match next_:
                    case DefaultMetricForecastStatus.ACTIVE | DefaultMetricForecastStatus.CLOSED:
                        return True
                return False
            case DefaultMetricForecastStatus.PENDING:
                return next_ == DefaultMetricForecastStatus.SUSPENDED
            case DefaultMetricForecastStatus.ACTIVE:
                return next_ == DefaultMetricForecastStatus.SUSPENDED
            case DefaultMetricForecastStatus.SUSPENDED:
                return next_ == DefaultMetricForecastStatus.CLOSED
        return False

    def move_to(self, next_: DefaultMetricForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default metric forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_load(self) -> float:
        return round(float(self.grace_days) - self.drift, 2)

    def copy(self) -> DefaultMetricForecast:
        return DefaultMetricForecast(
            code=self.code,
            label=self.label,
            drift=self.drift,
            dataset_id=self.dataset_id,
            limit=self.limit,
            tags=self.tags,
            name=self.name,
            grace_days=self.grace_days,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_metric_forecast(code: str, label: str) -> DefaultMetricForecast:
    """Starts a default metric forecast in status draft."""
    return DefaultMetricForecast(
        code=code,
        label=label,
        drift=0.0,
        dataset_id="",
        limit=0,
        tags=[],
        name="",
        grace_days=0,
        discount=0.0,
        status=DefaultMetricForecastStatus.DRAFT,
    )


class DefaultMetricForecastRule(Protocol):
    """A rule a default metric forecast must pass. Check returns its problems, or none."""

    def check(self, item: DefaultMetricForecast) -> list[str]: ...


@dataclass
class DefaultMetricForecastCodePrefixRule:
    prefix: str

    def check(self, item: DefaultMetricForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultMetricForecastNameLengthRule:
    max_length: int

    def check(self, item: DefaultMetricForecast) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultMetricForecastRequiredDatasetIdRule:
    message: str

    def check(self, item: DefaultMetricForecast) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultMetricForecastValidator:
    """Runs every rule of a default metric forecast."""

    rules: list[DefaultMetricForecastRule]

    def validate(self, item: DefaultMetricForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultMetricForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultMetricForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_metric_forecast_validator() -> DefaultMetricForecastValidator:
    return DefaultMetricForecastValidator(
        rules=[DefaultMetricForecastCodePrefixRule(prefix="ACM"), DefaultMetricForecastNameLengthRule(max_length=32), DefaultMetricForecastRequiredDatasetIdRule(message="default metric forecast needs a value")],
    )


class DefaultMetricForecastStore(Protocol):
    """Keeps default metric forecasts by code."""

    def find(self, code: str) -> DefaultMetricForecast | None: ...

    def save(self, item: DefaultMetricForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultMetricForecast]: ...


@dataclass
class MemoryDefaultMetricForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultMetricForecast]
    order: list[str]

    def find(self, code: str) -> DefaultMetricForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultMetricForecast) -> None:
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

    def list(self) -> list[DefaultMetricForecast]:
        out: list[DefaultMetricForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_metric_forecast_store() -> DefaultMetricForecastStore:
    return MemoryDefaultMetricForecastStore(items={}, order=[])


@dataclass
class CachedDefaultMetricForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultMetricForecastStore
    entries: dict[str, DefaultMetricForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultMetricForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultMetricForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultMetricForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultMetricForecast]:
        return self.inner.list()


def new_cached_default_metric_forecast_store(
    inner: MemoryDefaultMetricForecastStore,
    ttl: int,
    clock: Clock,
) -> DefaultMetricForecastStore:
    return CachedDefaultMetricForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultMetricForecastQuery:
    """Selects default metric forecasts. Empty fields match all."""

    label: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultMetricForecast) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultMetricForecast]) -> list[DefaultMetricForecast]:
        matched: list[DefaultMetricForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_metric_forecasts(
    store: DefaultMetricForecastStore,
    query: DefaultMetricForecastQuery,
) -> list[DefaultMetricForecast]:
    return query.apply(store.list())


class DefaultMetricForecastModifier(Protocol):
    """One step of the default metric forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultMetricForecast, value: float) -> float: ...


@dataclass
class TieredDefaultMetricForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultMetricForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumDefaultMetricForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultMetricForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DefaultMetricForecastLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: DefaultMetricForecast, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class DefaultMetricForecastEngine:
    """Runs the default metric forecast steps in order and keeps a trace of each."""

    steps: list[DefaultMetricForecastModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DefaultMetricForecast) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[DefaultMetricForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_default_metric_forecast_engine() -> DefaultMetricForecastEngine:
    return DefaultMetricForecastEngine(
        steps=[TieredDefaultMetricForecastAdjuster(bounds=[1192.0, 4569.0, 6560.0, 6655.0], rates=[1.1, 0.8, 1.11, 0.9]), MinimumDefaultMetricForecastAdjuster(minimum=40.6), DefaultMetricForecastLimitOffsetAdjuster(weight=0.93)],
        trace=[],
        floor=3.1,
        ceiling=41740.0,
    )


@dataclass
class DefaultMetricForecastView:
    """How screens and exports show a default metric forecast."""

    code: str
    label: str
    drift: str
    dataset_id: str
    limit_text: str
    name: str
    grace_days_text: str
    discount_text: str
    status_label: str


def to_default_metric_forecast_view(item: DefaultMetricForecast) -> DefaultMetricForecastView:
    return DefaultMetricForecastView(
        code=item.code,
        label=item.label,
        drift=format(item.drift, ".2f"),
        dataset_id=truncate(item.dataset_id, 64),
        limit_text=str(item.limit),
        name=item.name,
        grace_days_text=str(item.grace_days),
        discount_text=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_default_metric_forecast_views(items: list[DefaultMetricForecast]) -> list[DefaultMetricForecastView]:
    views: list[DefaultMetricForecastView] = []
    for item in items:
        views.append(to_default_metric_forecast_view(item))
    return views


def sum_default_metric_forecast_view(view: DefaultMetricForecastView) -> float:
    parsed_drift = float(view.drift)
    parsed_limit = int(view.limit_text)
    parsed_grace_days = int(view.grace_days_text)
    return parsed_drift + float(parsed_limit) + float(parsed_grace_days)


@dataclass
class DefaultMetricForecastReport:
    """Totals of default metric forecasts by label."""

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


def build_default_metric_forecast_report(
    title: str,
    items: list[DefaultMetricForecast],
    clock: Clock,
) -> DefaultMetricForecastReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return DefaultMetricForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_metric_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def default_metric_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 70286.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 70286.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_primary_analysis_segments_for_forecast(items: list[PrimaryAnalysisSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_default_metric_forecasts_from_segment(
    items: list[PrimaryAnalysisSegment],
) -> list[DefaultMetricForecast]:
    out: list[DefaultMetricForecast] = []
    for item in items:
        derived = new_default_metric_forecast(item.code + "-next", item.label())
        out.append(derived)
    return out


def split_default_metric_forecast(item: DefaultMetricForecast) -> float:
    return analysis_allocation_weight(2, True)
