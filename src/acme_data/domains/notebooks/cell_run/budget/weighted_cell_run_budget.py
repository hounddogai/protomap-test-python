"""Weighted cell run budgets: the record, its validation rules, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.threshold.parameter_slot import ParameterSlot, classify_parameter_slot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedCellRunBudgetStatus(StrEnum):
    """Where a weighted cell run budget is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WeightedCellRunBudget:
    """One weighted cell run budget, with what the planners need to act on it."""

    code: str
    label: str
    visible: bool
    summary: str
    column: str
    title: str
    sample_rate: float
    score: float
    status: WeightedCellRunBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedCellRunBudgetStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedCellRunBudgetStatus) -> bool:
        match self.status:
            case WeightedCellRunBudgetStatus.REQUESTED:
                match next_:
                    case WeightedCellRunBudgetStatus.GRANTED:
                        return True
                return False
            case WeightedCellRunBudgetStatus.GRANTED:
                match next_:
                    case WeightedCellRunBudgetStatus.REVOKED:
                        return True
                return False
            case WeightedCellRunBudgetStatus.REVOKED:
                return next_ == WeightedCellRunBudgetStatus.EXPIRED
        return False

    def move_to(self, next_: WeightedCellRunBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted cell run budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'weighted cell run budget'} {self.code}"

    def effective_value(self) -> float:
        return round(self.sample_rate * self.score, 2)

    def copy(self) -> WeightedCellRunBudget:
        return WeightedCellRunBudget(
            code=self.code,
            label=self.label,
            visible=self.visible,
            summary=self.summary,
            column=self.column,
            title=self.title,
            sample_rate=self.sample_rate,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_cell_run_budget(code: str, label: str) -> WeightedCellRunBudget:
    """Starts a weighted cell run budget in status requested."""
    return WeightedCellRunBudget(
        code=code,
        label=label,
        visible=False,
        summary="",
        column="",
        title="",
        sample_rate=0.0,
        score=0.0,
        status=WeightedCellRunBudgetStatus.REQUESTED,
    )


class WeightedCellRunBudgetRule(Protocol):
    """A rule a weighted cell run budget must pass. Check returns its problems, or none."""

    def check(self, item: WeightedCellRunBudget) -> list[str]: ...


@dataclass
class WeightedCellRunBudgetSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: WeightedCellRunBudget) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class WeightedCellRunBudgetCodeLengthRule:
    max_length: int

    def check(self, item: WeightedCellRunBudget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedCellRunBudgetAllowedLabelRule:
    allowed: list[str]

    def check(self, item: WeightedCellRunBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is not allowed"]
        return []


@dataclass
class WeightedCellRunBudgetLabelLengthRule:
    max_length: int

    def check(self, item: WeightedCellRunBudget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedCellRunBudgetVisibleGuardRule:
    limit: float

    def check(self, item: WeightedCellRunBudget) -> list[str]:
        if item.visible and item.sample_rate > self.limit:
            return [f"sample rate {item.sample_rate} exceeds {self.limit} while visible"]
        return []


@dataclass
class WeightedCellRunBudgetScoreRangeRule:
    min: float
    max: float

    def check(self, item: WeightedCellRunBudget) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedCellRunBudgetValidator:
    """Runs every rule of a weighted cell run budget."""

    rules: list[WeightedCellRunBudgetRule]

    def validate(self, item: WeightedCellRunBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedCellRunBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedCellRunBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_cell_run_budget_validator() -> WeightedCellRunBudgetValidator:
    return WeightedCellRunBudgetValidator(
        rules=[WeightedCellRunBudgetSampleRateRangeRule(min=0.5, max=3239.5), WeightedCellRunBudgetCodeLengthRule(max_length=3600), WeightedCellRunBudgetAllowedLabelRule(allowed=["weighted", "manual"]), WeightedCellRunBudgetLabelLengthRule(max_length=86400), WeightedCellRunBudgetVisibleGuardRule(limit=4.9), WeightedCellRunBudgetScoreRangeRule(min=9.9, max=2588.0)],
    )


@dataclass
class WeightedCellRunBudgetView:
    """How screens and exports show a weighted cell run budget."""

    code: str
    label: str
    visible: str
    summary_text: str
    column: str
    title_text: str
    sample_rate_text: str
    score_text: str
    status_label: str


def to_weighted_cell_run_budget_view(item: WeightedCellRunBudget) -> WeightedCellRunBudgetView:
    return WeightedCellRunBudgetView(
        code=truncate(item.code, 120),
        label=item.label,
        visible=f"{item.visible}",
        summary_text=item.summary,
        column=truncate(item.column, 40),
        title_text=item.title,
        sample_rate_text=format(item.sample_rate, ".2f"),
        score_text=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_cell_run_budget_views(items: list[WeightedCellRunBudget]) -> list[WeightedCellRunBudgetView]:
    views: list[WeightedCellRunBudgetView] = []
    for item in items:
        views.append(to_weighted_cell_run_budget_view(item))
    return views


def sum_weighted_cell_run_budget_view(view: WeightedCellRunBudgetView) -> float:
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_score = float(view.score_text)
    return parsed_sample_rate + parsed_score


@dataclass
class WeightedCellRunBudgetReport:
    """Totals of weighted cell run budgets by label."""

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


def build_weighted_cell_run_budget_report(
    title: str,
    items: list[WeightedCellRunBudget],
    clock: Clock,
) -> WeightedCellRunBudgetReport:
    groups: dict[str, list[WeightedCellRunBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedCellRunBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return WeightedCellRunBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_weighted_cell_run_budget_code(code: str) -> str:
    """Puts a weighted cell run budget code in its canonical WCRB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WCRB-"):
        return clean
    return f"WCRB-{clean.replace(' ', '-')}"


def weighted_cell_run_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def weighted_cell_run_budget_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_parameter_slots_for_budget(items: list[ParameterSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_weighted_cell_run_budgets_from_slot(items: list[ParameterSlot]) -> list[WeightedCellRunBudget]:
    out: list[WeightedCellRunBudget] = []
    for item in items:
        derived = new_weighted_cell_run_budget(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def summarize_weighted_cell_run_budget(item: WeightedCellRunBudget) -> str:
    return classify_parameter_slot(item.effective_value())
