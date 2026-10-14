"""Experiment forecasts: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ExperimentForecastStatus(StrEnum):
    """Where a experiment forecast is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ExperimentForecast:
    """A experiment forecast. Its code is unique within a tenant."""

    code: str
    name: str
    weight: float
    segment: str
    reviewer: str
    approved: bool
    notes: str
    freshness_hours: int
    discount: float
    owner_id: str
    status: ExperimentForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentForecastStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ExperimentForecastStatus) -> bool:
        match self.status:
            case ExperimentForecastStatus.CREATED:
                match next_:
                    case ExperimentForecastStatus.VALIDATED | ExperimentForecastStatus.PUBLISHED:
                        return True
                return False
            case ExperimentForecastStatus.VALIDATED:
                return next_ == ExperimentForecastStatus.PUBLISHED
            case ExperimentForecastStatus.PUBLISHED:
                return next_ == ExperimentForecastStatus.RETIRED
        return False

    def move_to(self, next_: ExperimentForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'experiment forecast'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.freshness_hours) + self.discount, 2)

    def copy(self) -> ExperimentForecast:
        return ExperimentForecast(
            code=self.code,
            name=self.name,
            weight=self.weight,
            segment=self.segment,
            reviewer=self.reviewer,
            approved=self.approved,
            notes=self.notes,
            freshness_hours=self.freshness_hours,
            discount=self.discount,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_experiment_forecast(code: str, name: str) -> ExperimentForecast:
    """Starts a experiment forecast in status created."""
    return ExperimentForecast(
        code=code,
        name=name,
        weight=0.0,
        segment="",
        reviewer="",
        approved=False,
        notes="",
        freshness_hours=0,
        discount=0.0,
        owner_id="",
        status=ExperimentForecastStatus.CREATED,
    )


class ExperimentForecastRule(Protocol):
    """A rule a experiment forecast must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentForecast) -> list[str]: ...


@dataclass
class ExperimentForecastReviewerLengthRule:
    max_length: int

    def check(self, item: ExperimentForecast) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentForecastNameLengthRule:
    max_length: int

    def check(self, item: ExperimentForecast) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentForecastRequiredReviewerRule:
    message: str

    def check(self, item: ExperimentForecast) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentForecastRequiredNameRule:
    message: str

    def check(self, item: ExperimentForecast) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentForecastRequiredCodeRule:
    message: str

    def check(self, item: ExperimentForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentForecastWeightRangeRule:
    min: float
    max: float

    def check(self, item: ExperimentForecast) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class ExperimentForecastValidator:
    """Runs every rule of a experiment forecast."""

    rules: list[ExperimentForecastRule]

    def validate(self, item: ExperimentForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExperimentForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_forecast_validator() -> ExperimentForecastValidator:
    return ExperimentForecastValidator(
        rules=[ExperimentForecastReviewerLengthRule(max_length=86400), ExperimentForecastNameLengthRule(max_length=32), ExperimentForecastRequiredReviewerRule(message="experiment forecast needs an entry"), ExperimentForecastRequiredNameRule(message="experiment forecast needs an entry"), ExperimentForecastRequiredCodeRule(message="experiment forecast needs an entry"), ExperimentForecastWeightRangeRule(min=6.2, max=3408.8)],
    )


class ExperimentForecastStore(Protocol):
    """Keeps experiment forecasts by code."""

    def find(self, code: str) -> ExperimentForecast | None: ...

    def save(self, item: ExperimentForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExperimentForecast]: ...


@dataclass
class MemoryExperimentForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExperimentForecast]
    order: list[str]

    def find(self, code: str) -> ExperimentForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExperimentForecast) -> None:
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

    def list(self) -> list[ExperimentForecast]:
        out: list[ExperimentForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_experiment_forecast_store() -> ExperimentForecastStore:
    return MemoryExperimentForecastStore(items={}, order=[])


@dataclass
class CachedExperimentForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExperimentForecastStore
    entries: dict[str, ExperimentForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExperimentForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExperimentForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExperimentForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExperimentForecast]:
        return self.inner.list()


def new_cached_experiment_forecast_store(
    inner: MemoryExperimentForecastStore,
    ttl: int,
    clock: Clock,
) -> ExperimentForecastStore:
    return CachedExperimentForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ExperimentForecastQuery:
    """Selects experiment forecasts. Empty fields match all."""

    segment: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExperimentForecast) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExperimentForecast]) -> list[ExperimentForecast]:
        matched: list[ExperimentForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_experiment_forecasts(
    store: ExperimentForecastStore,
    query: ExperimentForecastQuery,
) -> list[ExperimentForecast]:
    return query.apply(store.list())


class ExperimentForecastModifier(Protocol):
    """One step of the experiment forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExperimentForecast, value: float) -> float: ...


@dataclass
class ExperimentForecastFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: ExperimentForecast, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class FlaggedExperimentForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExperimentForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingExperimentForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExperimentForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SegmentExperimentForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: ExperimentForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumExperimentForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExperimentForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ExperimentForecastEngine:
    """Runs the experiment forecast steps in order and keeps a trace of each."""

    steps: list[ExperimentForecastModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ExperimentForecast) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExperimentForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_experiment_forecast_engine(flags: Registry) -> ExperimentForecastEngine:
    return ExperimentForecastEngine(
        steps=[ExperimentForecastFreshnessHoursOffsetAdjuster(weight=1.04), FlaggedExperimentForecastAdjuster(flags=flags, flag="experiment-forecast-manual", percent=5.8), RoundingExperimentForecastAdjuster(step=0.25), SegmentExperimentForecastAdjuster(factors={"west": 1.16, "south": 1.39, "central": 1.26}), MinimumExperimentForecastAdjuster(minimum=8.1)],
        trace=[],
        floor=3.8,
        ceiling=97185.3,
    )


@dataclass
class ExperimentForecastView:
    """How screens and exports show a experiment forecast."""

    code: str
    name: str
    weight: str
    segment: str
    reviewer_text: str
    approved: str
    notes: str
    freshness_hours: str
    discount_text: str
    owner_id: str
    status_label: str


def to_experiment_forecast_view(item: ExperimentForecast) -> ExperimentForecastView:
    return ExperimentForecastView(
        code=truncate(item.code, 120),
        name=item.name,
        weight=format(item.weight, ".2f"),
        segment=item.segment,
        reviewer_text=item.reviewer,
        approved=f"{item.approved}",
        notes=item.notes,
        freshness_hours=str(item.freshness_hours),
        discount_text=format(item.discount, ".2f"),
        owner_id=truncate(item.owner_id, 120),
        status_label=f"{item.status}".upper(),
    )


def to_experiment_forecast_views(items: list[ExperimentForecast]) -> list[ExperimentForecastView]:
    views: list[ExperimentForecastView] = []
    for item in items:
        views.append(to_experiment_forecast_view(item))
    return views


def sum_experiment_forecast_view(view: ExperimentForecastView) -> float:
    parsed_weight = float(view.weight)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_discount = float(view.discount_text)
    return parsed_weight + float(parsed_freshness_hours) + parsed_discount


@dataclass
class ExperimentForecastReport:
    """Totals of experiment forecasts by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_experiment_forecast_report(
    title: str,
    items: list[ExperimentForecast],
    clock: Clock,
) -> ExperimentForecastReport:
    groups: dict[str, list[ExperimentForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExperimentForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return ExperimentForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_experiment_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def experiment_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
