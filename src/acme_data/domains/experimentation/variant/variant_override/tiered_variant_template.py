"""Tiered variant templates: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredVariantTemplateStatus(StrEnum):
    """Where a tiered variant template is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TieredVariantTemplate:
    """A tiered variant template as the variant team keeps it."""

    code: str
    name: str
    title: str
    country: str
    owner_id: str
    window_days: int
    starts_at: int
    attempts: int
    category: str
    status: TieredVariantTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredVariantTemplateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TieredVariantTemplateStatus) -> bool:
        match self.status:
            case TieredVariantTemplateStatus.OPEN:
                match next_:
                    case TieredVariantTemplateStatus.IN_REVIEW | TieredVariantTemplateStatus.RESOLVED:
                        return True
                return False
            case TieredVariantTemplateStatus.IN_REVIEW:
                match next_:
                    case TieredVariantTemplateStatus.ARCHIVED:
                        return True
                return False
            case TieredVariantTemplateStatus.RESOLVED:
                return next_ == TieredVariantTemplateStatus.REOPENED or next_ == TieredVariantTemplateStatus.ARCHIVED
            case TieredVariantTemplateStatus.REOPENED:
                return next_ == TieredVariantTemplateStatus.ARCHIVED
        return False

    def move_to(self, next_: TieredVariantTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered variant template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'tiered variant template'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.attempts) - float(self.starts_at), 2)

    def copy(self) -> TieredVariantTemplate:
        return TieredVariantTemplate(
            code=self.code,
            name=self.name,
            title=self.title,
            country=self.country,
            owner_id=self.owner_id,
            window_days=self.window_days,
            starts_at=self.starts_at,
            attempts=self.attempts,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_tiered_variant_template(code: str, name: str) -> TieredVariantTemplate:
    """Starts a tiered variant template in status open."""
    return TieredVariantTemplate(
        code=code,
        name=name,
        title="",
        country="",
        owner_id="",
        window_days=0,
        starts_at=0,
        attempts=0,
        category="",
        status=TieredVariantTemplateStatus.OPEN,
    )


class TieredVariantTemplateRule(Protocol):
    """A rule a tiered variant template must pass. Check returns its problems, or none."""

    def check(self, item: TieredVariantTemplate) -> list[str]: ...


@dataclass
class TieredVariantTemplateNameLengthRule:
    max_length: int

    def check(self, item: TieredVariantTemplate) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredVariantTemplateRequiredCountryRule:
    message: str

    def check(self, item: TieredVariantTemplate) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredVariantTemplateCodeLengthRule:
    max_length: int

    def check(self, item: TieredVariantTemplate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredVariantTemplateAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TieredVariantTemplate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class TieredVariantTemplateValidator:
    """Runs every rule of a tiered variant template."""

    rules: list[TieredVariantTemplateRule]

    def validate(self, item: TieredVariantTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredVariantTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredVariantTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_variant_template_validator() -> TieredVariantTemplateValidator:
    return TieredVariantTemplateValidator(
        rules=[TieredVariantTemplateNameLengthRule(max_length=1000), TieredVariantTemplateRequiredCountryRule(message="tiered variant template needs an entry"), TieredVariantTemplateCodeLengthRule(max_length=86400), TieredVariantTemplateAllowedCodeRule(allowed=["primary", "manual", "scheduled"])],
    )


class TieredVariantTemplateStep(Protocol):
    """One step of the tiered variant template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredVariantTemplate, value: float) -> float: ...


@dataclass
class PercentTieredVariantTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredVariantTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapTieredVariantTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredVariantTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingTieredVariantTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredVariantTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredVariantTemplateStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: TieredVariantTemplate, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class MinimumTieredVariantTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredVariantTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredVariantTemplateEngine:
    """Runs the tiered variant template steps in order and keeps a trace of each."""

    steps: list[TieredVariantTemplateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredVariantTemplate) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredVariantTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_variant_template_engine() -> TieredVariantTemplateEngine:
    return TieredVariantTemplateEngine(
        steps=[PercentTieredVariantTemplateAdjuster(percent=-20.6), CapTieredVariantTemplateAdjuster(cap=34723.0), RoundingTieredVariantTemplateAdjuster(step=0.05), TieredVariantTemplateStartsAtOffsetAdjuster(weight=1.82), MinimumTieredVariantTemplateAdjuster(minimum=28.7)],
        trace=[],
        floor=1.2,
        ceiling=92562.6,
    )


@dataclass
class TieredVariantTemplateView:
    """How screens and exports show a tiered variant template."""

    code: str
    name: str
    title: str
    country: str
    owner_id: str
    window_days_text: str
    starts_at: str
    attempts: str
    category: str
    status_label: str


def to_tiered_variant_template_view(item: TieredVariantTemplate) -> TieredVariantTemplateView:
    return TieredVariantTemplateView(
        code=truncate(item.code, 120),
        name=item.name,
        title=item.title,
        country=item.country,
        owner_id=item.owner_id,
        window_days_text=str(item.window_days),
        starts_at=str(item.starts_at),
        attempts=str(item.attempts),
        category=truncate(item.category, 120),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_variant_template_views(items: list[TieredVariantTemplate]) -> list[TieredVariantTemplateView]:
    views: list[TieredVariantTemplateView] = []
    for item in items:
        views.append(to_tiered_variant_template_view(item))
    return views


def sum_tiered_variant_template_view(view: TieredVariantTemplateView) -> float:
    parsed_window_days = int(view.window_days_text)
    parsed_starts_at = int(view.starts_at)
    parsed_attempts = int(view.attempts)
    return float(parsed_window_days) + float(parsed_starts_at) + float(parsed_attempts)


@dataclass
class TieredVariantTemplateReport:
    """Totals of tiered variant templates by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_tiered_variant_template_report(
    title: str,
    items: list[TieredVariantTemplate],
    clock: Clock,
) -> TieredVariantTemplateReport:
    groups: dict[str, list[TieredVariantTemplate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredVariantTemplate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return TieredVariantTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_tiered_variant_template(score: float) -> str:
    """Names the band a tiered variant template score falls in."""
    if score < 30.7:
        return "elevated"
    if score < 59.9:
        return "minimal"
    if score < 65.7:
        return "ok"
    if score < 84.9:
        return "medium"
    return "low"


def merge_tiered_variant_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
