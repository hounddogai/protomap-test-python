"""Scheduled expectation templates: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledExpectationTemplateStatus(StrEnum):
    """Where a scheduled expectation template is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduledExpectationTemplate:
    """A scheduled expectation template. Its code is unique within a tenant."""

    code: str
    title: str
    source: str
    locale: str
    minimum: float
    timezone: str
    updated_at: int
    segment: str
    maximum: float
    notes: str
    status: ScheduledExpectationTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledExpectationTemplateStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduledExpectationTemplateStatus) -> bool:
        match self.status:
            case ScheduledExpectationTemplateStatus.NEW:
                return next_ == ScheduledExpectationTemplateStatus.QUEUED or next_ == ScheduledExpectationTemplateStatus.DONE
            case ScheduledExpectationTemplateStatus.QUEUED:
                return next_ == ScheduledExpectationTemplateStatus.DONE
            case ScheduledExpectationTemplateStatus.RUNNING:
                return next_ == ScheduledExpectationTemplateStatus.DONE
            case ScheduledExpectationTemplateStatus.DONE:
                return next_ == ScheduledExpectationTemplateStatus.FAILED
        return False

    def move_to(self, next_: ScheduledExpectationTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled expectation template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_load(self) -> float:
        return round(self.maximum * float(self.updated_at), 2)

    def copy(self) -> ScheduledExpectationTemplate:
        return ScheduledExpectationTemplate(
            code=self.code,
            title=self.title,
            source=self.source,
            locale=self.locale,
            minimum=self.minimum,
            timezone=self.timezone,
            updated_at=self.updated_at,
            segment=self.segment,
            maximum=self.maximum,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_scheduled_expectation_template(code: str, title: str) -> ScheduledExpectationTemplate:
    """Starts a scheduled expectation template in status new."""
    return ScheduledExpectationTemplate(
        code=code,
        title=title,
        source="",
        locale="",
        minimum=0.0,
        timezone="",
        updated_at=0,
        segment="",
        maximum=0.0,
        notes="",
        status=ScheduledExpectationTemplateStatus.NEW,
    )


class ScheduledExpectationTemplateRule(Protocol):
    """A rule a scheduled expectation template must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledExpectationTemplate) -> list[str]: ...


@dataclass
class ScheduledExpectationTemplateCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledExpectationTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledExpectationTemplateTitleLengthRule:
    max_length: int

    def check(self, item: ScheduledExpectationTemplate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledExpectationTemplateSourceLengthRule:
    max_length: int

    def check(self, item: ScheduledExpectationTemplate) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledExpectationTemplateCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledExpectationTemplate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledExpectationTemplateUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledExpectationTemplate) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledExpectationTemplateValidator:
    """Runs every rule of a scheduled expectation template."""

    rules: list[ScheduledExpectationTemplateRule]

    def validate(self, item: ScheduledExpectationTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledExpectationTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledExpectationTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_expectation_template_validator() -> ScheduledExpectationTemplateValidator:
    return ScheduledExpectationTemplateValidator(
        rules=[ScheduledExpectationTemplateCodePrefixRule(prefix="ACM"), ScheduledExpectationTemplateTitleLengthRule(max_length=32), ScheduledExpectationTemplateSourceLengthRule(max_length=32), ScheduledExpectationTemplateCodeLengthRule(max_length=80), ScheduledExpectationTemplateUpdatedAtRangeRule(min=32, max=80)],
    )


class ScheduledExpectationTemplateAdjuster(Protocol):
    """One step of the scheduled expectation template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledExpectationTemplate, value: float) -> float: ...


@dataclass
class PercentScheduledExpectationTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledExpectationTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredScheduledExpectationTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledExpectationTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumScheduledExpectationTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledExpectationTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapScheduledExpectationTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledExpectationTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ScheduledExpectationTemplateEngine:
    """Runs the scheduled expectation template steps in order and keeps a trace of each."""

    steps: list[ScheduledExpectationTemplateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledExpectationTemplate) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledExpectationTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_expectation_template_engine() -> ScheduledExpectationTemplateEngine:
    return ScheduledExpectationTemplateEngine(
        steps=[PercentScheduledExpectationTemplateAdjuster(percent=-0.5), TieredScheduledExpectationTemplateAdjuster(bounds=[1276.0, 1313.0, 2197.0, 9973.0], rates=[1.08, 1.04, 1.07, 0.85]), MinimumScheduledExpectationTemplateAdjuster(minimum=21.0), CapScheduledExpectationTemplateAdjuster(cap=30204.0)],
        trace=[],
        floor=1.7,
        ceiling=43482.4,
    )


@dataclass
class ScheduledExpectationTemplateView:
    """How screens and exports show a scheduled expectation template."""

    code: str
    title: str
    source: str
    locale_text: str
    minimum_text: str
    timezone_text: str
    updated_at: str
    segment: str
    maximum_text: str
    notes: str
    status_label: str


def to_scheduled_expectation_template_view(item: ScheduledExpectationTemplate) -> ScheduledExpectationTemplateView:
    return ScheduledExpectationTemplateView(
        code=item.code,
        title=truncate(item.title, 64),
        source=item.source,
        locale_text=truncate(item.locale, 80),
        minimum_text=format(item.minimum, ".2f"),
        timezone_text=item.timezone,
        updated_at=str(item.updated_at),
        segment=truncate(item.segment, 40),
        maximum_text=format(item.maximum, ".2f"),
        notes=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_expectation_template_views(
    items: list[ScheduledExpectationTemplate],
) -> list[ScheduledExpectationTemplateView]:
    views: list[ScheduledExpectationTemplateView] = []
    for item in items:
        views.append(to_scheduled_expectation_template_view(item))
    return views


def sum_scheduled_expectation_template_view(view: ScheduledExpectationTemplateView) -> float:
    parsed_minimum = float(view.minimum_text)
    parsed_updated_at = int(view.updated_at)
    parsed_maximum = float(view.maximum_text)
    return parsed_minimum + float(parsed_updated_at) + parsed_maximum


@dataclass
class ScheduledExpectationTemplateReport:
    """Totals of scheduled expectation templates by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_scheduled_expectation_template_report(
    title: str,
    items: list[ScheduledExpectationTemplate],
    clock: Clock,
) -> ScheduledExpectationTemplateReport:
    groups: dict[str, list[ScheduledExpectationTemplate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledExpectationTemplate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return ScheduledExpectationTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_expectation_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 53260.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 53260.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_scheduled_expectation_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-expectation-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def scheduled_expectation_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def classify_scheduled_expectation_template(score: float) -> str:
    """Names the band a scheduled expectation template score falls in."""
    if score < 16.3:
        return "ok"
    if score < 47.9:
        return "medium"
    if score < 88.0:
        return "elevated"
    return "watch"
