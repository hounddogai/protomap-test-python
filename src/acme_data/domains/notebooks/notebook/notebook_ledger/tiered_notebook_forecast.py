"""Tiered notebook forecasts: the record, its validation rules, stores, calculation, views, reports, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.variance.scheduled_notebook_request import (
    normalize_scheduled_notebook_request_code,
)
from acme_data.domains.notebooks.notebook.variance.seasonal_notebook_variance import SeasonalNotebookVariance
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredNotebookForecastStatus(StrEnum):
    """Where a tiered notebook forecast is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TieredNotebookForecast:
    """The record of a tiered notebook forecast and its current status."""

    code: str
    title: str
    score: float
    budget: float
    reviewer: str
    limit: int
    sample_rate: float
    status: TieredNotebookForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredNotebookForecastStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TieredNotebookForecastStatus) -> bool:
        match self.status:
            case TieredNotebookForecastStatus.IDLE:
                return next_ == TieredNotebookForecastStatus.WARMING or next_ == TieredNotebookForecastStatus.DRAINING
            case TieredNotebookForecastStatus.WARMING:
                match next_:
                    case TieredNotebookForecastStatus.READY | TieredNotebookForecastStatus.DRAINING:
                        return True
                return False
            case TieredNotebookForecastStatus.READY:
                match next_:
                    case TieredNotebookForecastStatus.DRAINING | TieredNotebookForecastStatus.STOPPED:
                        return True
                return False
            case TieredNotebookForecastStatus.DRAINING:
                match next_:
                    case TieredNotebookForecastStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredNotebookForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered notebook forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_volume(self) -> float:
        return round(self.score - float(self.limit), 2)

    def copy(self) -> TieredNotebookForecast:
        return TieredNotebookForecast(
            code=self.code,
            title=self.title,
            score=self.score,
            budget=self.budget,
            reviewer=self.reviewer,
            limit=self.limit,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_notebook_forecast(code: str, title: str) -> TieredNotebookForecast:
    """Starts a tiered notebook forecast in status idle."""
    return TieredNotebookForecast(
        code=code,
        title=title,
        score=0.0,
        budget=0.0,
        reviewer="",
        limit=0,
        sample_rate=0.0,
        status=TieredNotebookForecastStatus.IDLE,
    )


class TieredNotebookForecastRule(Protocol):
    """A rule a tiered notebook forecast must pass. Check returns its problems, or none."""

    def check(self, item: TieredNotebookForecast) -> list[str]: ...


@dataclass
class TieredNotebookForecastRequiredCodeRule:
    message: str

    def check(self, item: TieredNotebookForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredNotebookForecastTitleLengthRule:
    max_length: int

    def check(self, item: TieredNotebookForecast) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredNotebookForecastRequiredTitleRule:
    message: str

    def check(self, item: TieredNotebookForecast) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredNotebookForecastLimitRangeRule:
    min: int
    max: int

    def check(self, item: TieredNotebookForecast) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredNotebookForecastSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: TieredNotebookForecast) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class TieredNotebookForecastValidator:
    """Runs every rule of a tiered notebook forecast."""

    rules: list[TieredNotebookForecastRule]

    def validate(self, item: TieredNotebookForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredNotebookForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredNotebookForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_notebook_forecast_validator() -> TieredNotebookForecastValidator:
    return TieredNotebookForecastValidator(
        rules=[TieredNotebookForecastRequiredCodeRule(message="tiered notebook forecast needs a value"), TieredNotebookForecastTitleLengthRule(max_length=16), TieredNotebookForecastRequiredTitleRule(message="tiered notebook forecast needs this field"), TieredNotebookForecastLimitRangeRule(min=120, max=3600), TieredNotebookForecastSampleRateRangeRule(min=6.7, max=3870.7)],
    )


class TieredNotebookForecastStore(Protocol):
    """Keeps tiered notebook forecasts by code."""

    def find(self, code: str) -> TieredNotebookForecast | None: ...

    def save(self, item: TieredNotebookForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredNotebookForecast]: ...


@dataclass
class MemoryTieredNotebookForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredNotebookForecast]
    order: list[str]

    def find(self, code: str) -> TieredNotebookForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredNotebookForecast) -> None:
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

    def list(self) -> list[TieredNotebookForecast]:
        out: list[TieredNotebookForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_notebook_forecast_store() -> TieredNotebookForecastStore:
    return MemoryTieredNotebookForecastStore(items={}, order=[])


@dataclass
class CachedTieredNotebookForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredNotebookForecastStore
    entries: dict[str, TieredNotebookForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredNotebookForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredNotebookForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredNotebookForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredNotebookForecast]:
        return self.inner.list()


def new_cached_tiered_notebook_forecast_store(
    inner: MemoryTieredNotebookForecastStore,
    ttl: int,
    clock: Clock,
) -> TieredNotebookForecastStore:
    return CachedTieredNotebookForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredNotebookForecastQuery:
    """Selects tiered notebook forecasts. Empty fields match all."""

    title: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredNotebookForecast) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredNotebookForecast]) -> list[TieredNotebookForecast]:
        matched: list[TieredNotebookForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_notebook_forecasts(
    store: TieredNotebookForecastStore,
    query: TieredNotebookForecastQuery,
) -> list[TieredNotebookForecast]:
    return query.apply(store.list())


class TieredNotebookForecastStep(Protocol):
    """One step of the tiered notebook forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredNotebookForecast, value: float) -> float: ...


@dataclass
class CapTieredNotebookForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredNotebookForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedTieredNotebookForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredNotebookForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentTieredNotebookForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredNotebookForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredNotebookForecastEngine:
    """Runs the tiered notebook forecast steps in order and keeps a trace of each."""

    steps: list[TieredNotebookForecastStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredNotebookForecast) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[TieredNotebookForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_notebook_forecast_engine(flags: Registry) -> TieredNotebookForecastEngine:
    return TieredNotebookForecastEngine(
        steps=[CapTieredNotebookForecastAdjuster(cap=27604.0), FlaggedTieredNotebookForecastAdjuster(flags=flags, flag="tiered-notebook-forecast-batched", percent=8.2), PercentTieredNotebookForecastAdjuster(percent=-20.7)],
        trace=[],
        floor=4.2,
        ceiling=94320.2,
    )


@dataclass
class TieredNotebookForecastView:
    """How screens and exports show a tiered notebook forecast."""

    code: str
    title: str
    score_text: str
    budget_text: str
    reviewer: str
    limit_text: str
    sample_rate: str
    status_label: str


def to_tiered_notebook_forecast_view(item: TieredNotebookForecast) -> TieredNotebookForecastView:
    return TieredNotebookForecastView(
        code=item.code,
        title=item.title,
        score_text=format(item.score, ".2f"),
        budget_text=format(item.budget, ".2f"),
        reviewer=item.reviewer,
        limit_text=str(item.limit),
        sample_rate=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_notebook_forecast_views(items: list[TieredNotebookForecast]) -> list[TieredNotebookForecastView]:
    views: list[TieredNotebookForecastView] = []
    for item in items:
        views.append(to_tiered_notebook_forecast_view(item))
    return views


def sum_tiered_notebook_forecast_view(view: TieredNotebookForecastView) -> float:
    parsed_score = float(view.score_text)
    parsed_budget = float(view.budget_text)
    parsed_limit = int(view.limit_text)
    return parsed_score + parsed_budget + float(parsed_limit)


@dataclass
class TieredNotebookForecastReport:
    """Totals of tiered notebook forecasts by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_tiered_notebook_forecast_report(
    title: str,
    items: list[TieredNotebookForecast],
    clock: Clock,
) -> TieredNotebookForecastReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return TieredNotebookForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_tiered_notebook_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-notebook-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def tiered_notebook_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def normalize_tiered_notebook_forecast_code(code: str) -> str:
    """Puts a tiered notebook forecast code in its canonical TNF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TNF-"):
        return clean
    return f"TNF-{clean.replace(' ', '-')}"


def merge_tiered_notebook_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_seasonal_notebook_variances_for_forecast(items: list[SeasonalNotebookVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_tiered_notebook_forecasts_from_variance(
    items: list[SeasonalNotebookVariance],
) -> list[TieredNotebookForecast]:
    out: list[TieredNotebookForecast] = []
    for item in items:
        derived = new_tiered_notebook_forecast(item.code + "-copy", item.label())
        out.append(derived)
    return out


def normalize_tiered_notebook_forecast(item: TieredNotebookForecast) -> str:
    return normalize_scheduled_notebook_request_code(item.code)
