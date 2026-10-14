"""Parameter tiers: the record, its validation rules, views, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.estimate.notebook_estimate import NotebookEstimate
from acme_data.domains.notebooks.notebook.estimate.notebook_plan import normalize_notebook_plan_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ParameterTierStatus(StrEnum):
    """Where a parameter tier is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ParameterTier:
    """A parameter tier. Its code is unique within a tenant."""

    code: str
    title: str
    unit: str
    summary: str
    attributes: dict[str, str]
    score: float
    status: ParameterTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterTierStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ParameterTierStatus) -> bool:
        match self.status:
            case ParameterTierStatus.PLANNED:
                match next_:
                    case ParameterTierStatus.SCHEDULED:
                        return True
                return False
            case ParameterTierStatus.SCHEDULED:
                match next_:
                    case ParameterTierStatus.IN_PROGRESS | ParameterTierStatus.COMPLETED:
                        return True
                return False
            case ParameterTierStatus.IN_PROGRESS:
                return next_ == ParameterTierStatus.COMPLETED or next_ == ParameterTierStatus.CANCELLED
            case ParameterTierStatus.COMPLETED:
                return next_ == ParameterTierStatus.CANCELLED
        return False

    def move_to(self, next_: ParameterTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> ParameterTier:
        return ParameterTier(
            code=self.code,
            title=self.title,
            unit=self.unit,
            summary=self.summary,
            attributes=self.attributes,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_parameter_tier(code: str, title: str) -> ParameterTier:
    """Starts a parameter tier in status planned."""
    return ParameterTier(
        code=code,
        title=title,
        unit="",
        summary="",
        attributes={},
        score=0.0,
        status=ParameterTierStatus.PLANNED,
    )


class ParameterTierRule(Protocol):
    """A rule a parameter tier must pass. Check returns its problems, or none."""

    def check(self, item: ParameterTier) -> list[str]: ...


@dataclass
class ParameterTierUnitLengthRule:
    max_length: int

    def check(self, item: ParameterTier) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterTierRequiredSummaryRule:
    message: str

    def check(self, item: ParameterTier) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterTierTitleLengthRule:
    max_length: int

    def check(self, item: ParameterTier) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterTierAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ParameterTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is unknown"]
        return []


@dataclass
class ParameterTierCodePrefixRule:
    prefix: str

    def check(self, item: ParameterTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ParameterTierValidator:
    """Runs every rule of a parameter tier."""

    rules: list[ParameterTierRule]

    def validate(self, item: ParameterTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ParameterTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ParameterTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_parameter_tier_validator() -> ParameterTierValidator:
    return ParameterTierValidator(
        rules=[ParameterTierUnitLengthRule(max_length=3600), ParameterTierRequiredSummaryRule(message="parameter tier needs an entry"), ParameterTierTitleLengthRule(max_length=86400), ParameterTierAllowedTitleRule(allowed=["seasonal", "global"]), ParameterTierCodePrefixRule(prefix="Q")],
    )


@dataclass
class ParameterTierView:
    """How screens and exports show a parameter tier."""

    code: str
    title: str
    unit: str
    summary: str
    score_text: str
    status_label: str


def to_parameter_tier_view(item: ParameterTier) -> ParameterTierView:
    return ParameterTierView(
        code=item.code,
        title=truncate(item.title, 40),
        unit=item.unit,
        summary=item.summary,
        score_text=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_parameter_tier_views(items: list[ParameterTier]) -> list[ParameterTierView]:
    views: list[ParameterTierView] = []
    for item in items:
        views.append(to_parameter_tier_view(item))
    return views


def sum_parameter_tier_view(view: ParameterTierView) -> float:
    parsed_score = float(view.score_text)
    return parsed_score


@dataclass
class ParameterTierReport:
    """Totals of parameter tiers by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_parameter_tier_report(title: str, items: list[ParameterTier], clock: Clock) -> ParameterTierReport:
    groups: dict[str, list[ParameterTier]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ParameterTier] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ParameterTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def parameter_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.35
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_parameter_tier(score: float) -> str:
    """Names the band a parameter tier score falls in."""
    if score < 3.7:
        return "high"
    if score < 25.9:
        return "critical"
    if score < 38.2:
        return "ok"
    if score < 52.9:
        return "minimal"
    return "low"


def summarize_notebook_estimates_for_tier(items: list[NotebookEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_parameter_tiers_from_estimate(items: list[NotebookEstimate]) -> list[ParameterTier]:
    out: list[ParameterTier] = []
    for item in items:
        derived = new_parameter_tier(item.code + "-copy", item.label())
        out.append(derived)
    return out


def merge_parameter_tier(item: ParameterTier) -> str:
    return normalize_notebook_plan_code(item.code)
