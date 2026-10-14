"""Weighted view templates: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedViewTemplateStatus(StrEnum):
    """Where a weighted view template is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WeightedViewTemplate:
    """One weighted view template, with what the planners need to act on it."""

    code: str
    title: str
    duration_minutes: int
    currency: str
    contact_email: str
    floor_value: float
    region: str
    schema_version: int
    status: WeightedViewTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedViewTemplateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WeightedViewTemplateStatus) -> bool:
        match self.status:
            case WeightedViewTemplateStatus.DRAFT:
                return next_ == WeightedViewTemplateStatus.CLOSED
            case WeightedViewTemplateStatus.PENDING:
                return next_ == WeightedViewTemplateStatus.ACTIVE or next_ == WeightedViewTemplateStatus.SUSPENDED
            case WeightedViewTemplateStatus.ACTIVE:
                match next_:
                    case WeightedViewTemplateStatus.CLOSED:
                        return True
                return False
            case WeightedViewTemplateStatus.SUSPENDED:
                return next_ == WeightedViewTemplateStatus.CLOSED
        return False

    def move_to(self, next_: WeightedViewTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted view template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'weighted view template'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.duration_minutes) - self.floor_value, 2)

    def copy(self) -> WeightedViewTemplate:
        return WeightedViewTemplate(
            code=self.code,
            title=self.title,
            duration_minutes=self.duration_minutes,
            currency=self.currency,
            contact_email=self.contact_email,
            floor_value=self.floor_value,
            region=self.region,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_weighted_view_template(code: str, title: str) -> WeightedViewTemplate:
    """Starts a weighted view template in status draft."""
    return WeightedViewTemplate(
        code=code,
        title=title,
        duration_minutes=0,
        currency="",
        contact_email="",
        floor_value=0.0,
        region="",
        schema_version=0,
        status=WeightedViewTemplateStatus.DRAFT,
    )


class WeightedViewTemplateRule(Protocol):
    """A rule a weighted view template must pass. Check returns its problems, or none."""

    def check(self, item: WeightedViewTemplate) -> list[str]: ...


@dataclass
class WeightedViewTemplateCurrencyLengthRule:
    max_length: int

    def check(self, item: WeightedViewTemplate) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedViewTemplateRequiredContactEmailRule:
    message: str

    def check(self, item: WeightedViewTemplate) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedViewTemplateSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: WeightedViewTemplate) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedViewTemplateRequiredCurrencyRule:
    message: str

    def check(self, item: WeightedViewTemplate) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedViewTemplateValidator:
    """Runs every rule of a weighted view template."""

    rules: list[WeightedViewTemplateRule]

    def validate(self, item: WeightedViewTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedViewTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedViewTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_view_template_validator() -> WeightedViewTemplateValidator:
    return WeightedViewTemplateValidator(
        rules=[WeightedViewTemplateCurrencyLengthRule(max_length=64), WeightedViewTemplateRequiredContactEmailRule(message="weighted view template needs this field"), WeightedViewTemplateSchemaVersionRangeRule(min=32, max=64), WeightedViewTemplateRequiredCurrencyRule(message="weighted view template needs an entry")],
    )


class WeightedViewTemplateAdjuster(Protocol):
    """One step of the weighted view template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedViewTemplate, value: float) -> float: ...


@dataclass
class FlaggedWeightedViewTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedViewTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredWeightedViewTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedViewTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionWeightedViewTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: WeightedViewTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapWeightedViewTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedViewTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WeightedViewTemplateEngine:
    """Runs the weighted view template steps in order and keeps a trace of each."""

    steps: list[WeightedViewTemplateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WeightedViewTemplate) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedViewTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_weighted_view_template_engine(flags: Registry) -> WeightedViewTemplateEngine:
    return WeightedViewTemplateEngine(
        steps=[FlaggedWeightedViewTemplateAdjuster(flags=flags, flag="weighted-view-template-adaptive", percent=3.4), TieredWeightedViewTemplateAdjuster(bounds=[1002.0, 2815.0, 4156.0, 4767.0], rates=[0.94, 1.2, 1.03, 1.12]), RegionWeightedViewTemplateAdjuster(factors={"north": 1.24, "west": 1.05, "south": 1.26}), CapWeightedViewTemplateAdjuster(cap=33002.0)],
        trace=[],
        floor=4.5,
        ceiling=26955.7,
    )


@dataclass
class WeightedViewTemplateView:
    """How screens and exports show a weighted view template."""

    code_text: str
    title: str
    duration_minutes: str
    currency: str
    contact_email: str
    floor_value_text: str
    region_text: str
    schema_version: str
    status_label: str


def to_weighted_view_template_view(item: WeightedViewTemplate) -> WeightedViewTemplateView:
    return WeightedViewTemplateView(
        code_text=item.code,
        title=truncate(item.title, 80),
        duration_minutes=str(item.duration_minutes),
        currency=item.currency,
        contact_email=truncate(item.contact_email, 80),
        floor_value_text=format(item.floor_value, ".2f"),
        region_text=item.region,
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_view_template_views(items: list[WeightedViewTemplate]) -> list[WeightedViewTemplateView]:
    views: list[WeightedViewTemplateView] = []
    for item in items:
        views.append(to_weighted_view_template_view(item))
    return views


def sum_weighted_view_template_view(view: WeightedViewTemplateView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_floor_value = float(view.floor_value_text)
    parsed_schema_version = int(view.schema_version)
    return float(parsed_duration_minutes) + parsed_floor_value + float(parsed_schema_version)


@dataclass
class WeightedViewTemplateReport:
    """Totals of weighted view templates by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_weighted_view_template_report(
    title: str,
    items: list[WeightedViewTemplate],
    clock: Clock,
) -> WeightedViewTemplateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return WeightedViewTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_view_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 39852.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 39852.0:
            break
        spent += amount
        accepted += 1
    return accepted


def weighted_view_template_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
