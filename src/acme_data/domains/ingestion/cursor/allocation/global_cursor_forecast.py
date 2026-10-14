"""Global cursor forecasts: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.threshold.cursor_preference import CursorPreference
from acme_data.domains.ingestion.cursor.threshold.cursor_quota import normalize_cursor_quota_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalCursorForecastStatus(StrEnum):
    """Where a global cursor forecast is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GlobalCursorForecast:
    """A global cursor forecast as the cursor team keeps it."""

    code: str
    name: str
    sample_rate: float
    title: str
    floor_value: float
    ceiling: float
    reviewer: str
    locale: str
    timezone: str
    unit: str
    approved: bool
    status: GlobalCursorForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalCursorForecastStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GlobalCursorForecastStatus) -> bool:
        match self.status:
            case GlobalCursorForecastStatus.IDLE:
                match next_:
                    case GlobalCursorForecastStatus.WARMING | GlobalCursorForecastStatus.READY:
                        return True
                return False
            case GlobalCursorForecastStatus.WARMING:
                match next_:
                    case GlobalCursorForecastStatus.DRAINING:
                        return True
                return False
            case GlobalCursorForecastStatus.READY:
                return next_ == GlobalCursorForecastStatus.DRAINING or next_ == GlobalCursorForecastStatus.STOPPED
            case GlobalCursorForecastStatus.DRAINING:
                return next_ == GlobalCursorForecastStatus.STOPPED
        return False

    def move_to(self, next_: GlobalCursorForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global cursor forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_volume(self) -> float:
        return round(self.ceiling - self.sample_rate, 2)

    def copy(self) -> GlobalCursorForecast:
        return GlobalCursorForecast(
            code=self.code,
            name=self.name,
            sample_rate=self.sample_rate,
            title=self.title,
            floor_value=self.floor_value,
            ceiling=self.ceiling,
            reviewer=self.reviewer,
            locale=self.locale,
            timezone=self.timezone,
            unit=self.unit,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_global_cursor_forecast(code: str, name: str) -> GlobalCursorForecast:
    """Starts a global cursor forecast in status idle."""
    return GlobalCursorForecast(
        code=code,
        name=name,
        sample_rate=0.0,
        title="",
        floor_value=0.0,
        ceiling=0.0,
        reviewer="",
        locale="",
        timezone="",
        unit="",
        approved=False,
        status=GlobalCursorForecastStatus.IDLE,
    )


class GlobalCursorForecastRule(Protocol):
    """A rule a global cursor forecast must pass. Check returns its problems, or none."""

    def check(self, item: GlobalCursorForecast) -> list[str]: ...


@dataclass
class GlobalCursorForecastTitleLengthRule:
    max_length: int

    def check(self, item: GlobalCursorForecast) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalCursorForecastCodeLengthRule:
    max_length: int

    def check(self, item: GlobalCursorForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalCursorForecastRequiredCodeRule:
    message: str

    def check(self, item: GlobalCursorForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalCursorForecastReviewerLengthRule:
    max_length: int

    def check(self, item: GlobalCursorForecast) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalCursorForecastValidator:
    """Runs every rule of a global cursor forecast."""

    rules: list[GlobalCursorForecastRule]

    def validate(self, item: GlobalCursorForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalCursorForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalCursorForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_cursor_forecast_validator() -> GlobalCursorForecastValidator:
    return GlobalCursorForecastValidator(
        rules=[GlobalCursorForecastTitleLengthRule(max_length=86400), GlobalCursorForecastCodeLengthRule(max_length=120), GlobalCursorForecastRequiredCodeRule(message="global cursor forecast needs this field"), GlobalCursorForecastReviewerLengthRule(max_length=120)],
    )


class GlobalCursorForecastAdjuster(Protocol):
    """One step of the global cursor forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalCursorForecast, value: float) -> float: ...


@dataclass
class TieredGlobalCursorForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalCursorForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapGlobalCursorForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalCursorForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumGlobalCursorForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalCursorForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentGlobalCursorForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalCursorForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedGlobalCursorForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalCursorForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalCursorForecastEngine:
    """Runs the global cursor forecast steps in order and keeps a trace of each."""

    steps: list[GlobalCursorForecastAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlobalCursorForecast) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[GlobalCursorForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_global_cursor_forecast_engine(flags: Registry) -> GlobalCursorForecastEngine:
    return GlobalCursorForecastEngine(
        steps=[TieredGlobalCursorForecastAdjuster(bounds=[1491.0, 2077.0, 6676.0, 8763.0], rates=[0.91, 1.09, 1.11, 0.88]), CapGlobalCursorForecastAdjuster(cap=33382.0), MinimumGlobalCursorForecastAdjuster(minimum=41.7), PercentGlobalCursorForecastAdjuster(percent=5.6), FlaggedGlobalCursorForecastAdjuster(flags=flags, flag="global-cursor-forecast-capped", percent=-8.9)],
        trace=[],
        floor=4.3,
        ceiling=71843.8,
    )


@dataclass
class GlobalCursorForecastView:
    """How screens and exports show a global cursor forecast."""

    code: str
    name: str
    sample_rate: str
    title: str
    floor_value_text: str
    ceiling_text: str
    reviewer: str
    locale_text: str
    timezone: str
    unit: str
    approved_text: str
    status_label: str


def to_global_cursor_forecast_view(item: GlobalCursorForecast) -> GlobalCursorForecastView:
    return GlobalCursorForecastView(
        code=truncate(item.code, 64),
        name=truncate(item.name, 80),
        sample_rate=format(item.sample_rate, ".2f"),
        title=truncate(item.title, 80),
        floor_value_text=format(item.floor_value, ".2f"),
        ceiling_text=format(item.ceiling, ".2f"),
        reviewer=item.reviewer,
        locale_text=truncate(item.locale, 40),
        timezone=truncate(item.timezone, 40),
        unit=item.unit,
        approved_text=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_global_cursor_forecast_views(items: list[GlobalCursorForecast]) -> list[GlobalCursorForecastView]:
    views: list[GlobalCursorForecastView] = []
    for item in items:
        views.append(to_global_cursor_forecast_view(item))
    return views


def sum_global_cursor_forecast_view(view: GlobalCursorForecastView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_floor_value = float(view.floor_value_text)
    parsed_ceiling = float(view.ceiling_text)
    return parsed_sample_rate + parsed_floor_value + parsed_ceiling


@dataclass
class GlobalCursorForecastReport:
    """Totals of global cursor forecasts by locale."""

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


def build_global_cursor_forecast_report(
    title: str,
    items: list[GlobalCursorForecast],
    clock: Clock,
) -> GlobalCursorForecastReport:
    groups: dict[str, list[GlobalCursorForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalCursorForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return GlobalCursorForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_cursor_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def normalize_global_cursor_forecast_code(code: str) -> str:
    """Puts a global cursor forecast code in its canonical GCF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GCF-"):
        return clean
    return f"GCF-{clean.replace(' ', '-')}"


def merge_global_cursor_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_global_cursor_forecast(score: float) -> str:
    """Names the band a global cursor forecast score falls in."""
    if score < 5.5:
        return "watch"
    if score < 71.8:
        return "ok"
    if score < 72.1:
        return "medium"
    return "high"


def summarize_cursor_preferences_for_forecast(items: list[CursorPreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_global_cursor_forecasts_from_preference(items: list[CursorPreference]) -> list[GlobalCursorForecast]:
    out: list[GlobalCursorForecast] = []
    for item in items:
        derived = new_global_cursor_forecast(item.code + "-draft", item.label())
        out.append(derived)
    return out


def rank_global_cursor_forecast(item: GlobalCursorForecast) -> str:
    return normalize_cursor_quota_code(item.code)
