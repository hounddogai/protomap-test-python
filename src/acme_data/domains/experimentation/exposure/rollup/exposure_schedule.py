"""Exposure schedules: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ExposureScheduleStatus(StrEnum):
    """Where a exposure schedule is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ExposureSchedule:
    """A exposure schedule. Its code is unique within a tenant."""

    code: str
    title: str
    freshness_hours: int
    discount: float
    ratio: float
    floor_value: float
    archived: bool
    timezone: str
    owner_id: str
    name: str
    status: ExposureScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureScheduleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ExposureScheduleStatus) -> bool:
        match self.status:
            case ExposureScheduleStatus.CREATED:
                return next_ == ExposureScheduleStatus.RETIRED
            case ExposureScheduleStatus.VALIDATED:
                return next_ == ExposureScheduleStatus.RETIRED
            case ExposureScheduleStatus.PUBLISHED:
                return next_ == ExposureScheduleStatus.RETIRED
        return False

    def move_to(self, next_: ExposureScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_total(self) -> float:
        return round(float(self.freshness_hours) * self.ratio, 2)

    def copy(self) -> ExposureSchedule:
        return ExposureSchedule(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            discount=self.discount,
            ratio=self.ratio,
            floor_value=self.floor_value,
            archived=self.archived,
            timezone=self.timezone,
            owner_id=self.owner_id,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_exposure_schedule(code: str, title: str) -> ExposureSchedule:
    """Starts a exposure schedule in status created."""
    return ExposureSchedule(
        code=code,
        title=title,
        freshness_hours=0,
        discount=0.0,
        ratio=0.0,
        floor_value=0.0,
        archived=False,
        timezone="",
        owner_id="",
        name="",
        status=ExposureScheduleStatus.CREATED,
    )


class ExposureScheduleRule(Protocol):
    """A rule a exposure schedule must pass. Check returns its problems, or none."""

    def check(self, item: ExposureSchedule) -> list[str]: ...


@dataclass
class ExposureScheduleTitleLengthRule:
    max_length: int

    def check(self, item: ExposureSchedule) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureScheduleOwnerIdLengthRule:
    max_length: int

    def check(self, item: ExposureSchedule) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureScheduleFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: ExposureSchedule) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExposureScheduleAllowedNameRule:
    allowed: list[str]

    def check(self, item: ExposureSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is above maximum"]
        return []


@dataclass
class ExposureScheduleTimezoneLengthRule:
    max_length: int

    def check(self, item: ExposureSchedule) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureScheduleValidator:
    """Runs every rule of a exposure schedule."""

    rules: list[ExposureScheduleRule]

    def validate(self, item: ExposureSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExposureSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExposureSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_exposure_schedule_validator() -> ExposureScheduleValidator:
    return ExposureScheduleValidator(
        rules=[ExposureScheduleTitleLengthRule(max_length=86400), ExposureScheduleOwnerIdLengthRule(max_length=80), ExposureScheduleFreshnessHoursRangeRule(min=80, max=86400), ExposureScheduleAllowedNameRule(allowed=["adaptive"]), ExposureScheduleTimezoneLengthRule(max_length=32)],
    )


class ExposureScheduleStep(Protocol):
    """One step of the exposure schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExposureSchedule, value: float) -> float: ...


@dataclass
class TitleExposureScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ExposureSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumExposureScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExposureSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ExposureScheduleFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: ExposureSchedule, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class TieredExposureScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExposureSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapExposureScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExposureSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ExposureScheduleEngine:
    """Runs the exposure schedule steps in order and keeps a trace of each."""

    steps: list[ExposureScheduleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ExposureSchedule) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExposureSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_exposure_schedule_engine() -> ExposureScheduleEngine:
    return ExposureScheduleEngine(
        steps=[TitleExposureScheduleAdjuster(factors={"west": 0.91}), MinimumExposureScheduleAdjuster(minimum=11.5), ExposureScheduleFloorValueOffsetAdjuster(weight=1.23), TieredExposureScheduleAdjuster(bounds=[670.0, 8362.0], rates=[0.94, 0.98]), CapExposureScheduleAdjuster(cap=3232.0)],
        trace=[],
        floor=3.9,
        ceiling=61195.7,
    )


@dataclass
class ExposureScheduleView:
    """How screens and exports show a exposure schedule."""

    code_text: str
    title: str
    freshness_hours_text: str
    discount: str
    ratio_text: str
    floor_value: str
    archived: str
    timezone_text: str
    owner_id_text: str
    name: str
    status_label: str


def to_exposure_schedule_view(item: ExposureSchedule) -> ExposureScheduleView:
    return ExposureScheduleView(
        code_text=item.code,
        title=item.title,
        freshness_hours_text=str(item.freshness_hours),
        discount=format(item.discount, ".2f"),
        ratio_text=format(item.ratio, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        archived=f"{item.archived}",
        timezone_text=item.timezone,
        owner_id_text=truncate(item.owner_id, 64),
        name=truncate(item.name, 64),
        status_label=f"{item.status}".upper(),
    )


def to_exposure_schedule_views(items: list[ExposureSchedule]) -> list[ExposureScheduleView]:
    views: list[ExposureScheduleView] = []
    for item in items:
        views.append(to_exposure_schedule_view(item))
    return views


def sum_exposure_schedule_view(view: ExposureScheduleView) -> float:
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_discount = float(view.discount)
    parsed_ratio = float(view.ratio_text)
    return float(parsed_freshness_hours) + parsed_discount + parsed_ratio


@dataclass
class ExposureScheduleReport:
    """Totals of exposure schedules by title."""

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


def build_exposure_schedule_report(
    title: str,
    items: list[ExposureSchedule],
    clock: Clock,
) -> ExposureScheduleReport:
    groups: dict[str, list[ExposureSchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExposureSchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return ExposureScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def exposure_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 85017.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 85017.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_exposure_schedule(score: float) -> str:
    """Names the band a exposure schedule score falls in."""
    if score < 5.8:
        return "minimal"
    if score < 94.7:
        return "medium"
    return "critical"
