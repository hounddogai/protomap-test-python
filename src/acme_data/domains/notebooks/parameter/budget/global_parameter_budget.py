"""Global parameter budgets: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalParameterBudgetStatus(StrEnum):
    """Where a global parameter budget is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GlobalParameterBudget:
    """A global parameter budget. Its code is unique within a tenant."""

    code: str
    title: str
    summary: str
    starts_at: int
    visible: bool
    cost: float
    status: GlobalParameterBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalParameterBudgetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GlobalParameterBudgetStatus) -> bool:
        match self.status:
            case GlobalParameterBudgetStatus.DRAFT:
                return next_ == GlobalParameterBudgetStatus.PENDING
            case GlobalParameterBudgetStatus.PENDING:
                match next_:
                    case GlobalParameterBudgetStatus.ACTIVE | GlobalParameterBudgetStatus.SUSPENDED:
                        return True
                return False
            case GlobalParameterBudgetStatus.ACTIVE:
                return next_ == GlobalParameterBudgetStatus.CLOSED
            case GlobalParameterBudgetStatus.SUSPENDED:
                match next_:
                    case GlobalParameterBudgetStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalParameterBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global parameter budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_exposure(self) -> float:
        return round(float(self.starts_at) + self.cost, 2)

    def copy(self) -> GlobalParameterBudget:
        return GlobalParameterBudget(
            code=self.code,
            title=self.title,
            summary=self.summary,
            starts_at=self.starts_at,
            visible=self.visible,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_global_parameter_budget(code: str, title: str) -> GlobalParameterBudget:
    """Starts a global parameter budget in status draft."""
    return GlobalParameterBudget(
        code=code,
        title=title,
        summary="",
        starts_at=0,
        visible=False,
        cost=0.0,
        status=GlobalParameterBudgetStatus.DRAFT,
    )


class GlobalParameterBudgetRule(Protocol):
    """A rule a global parameter budget must pass. Check returns its problems, or none."""

    def check(self, item: GlobalParameterBudget) -> list[str]: ...


@dataclass
class GlobalParameterBudgetRequiredTitleRule:
    message: str

    def check(self, item: GlobalParameterBudget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalParameterBudgetCodeLengthRule:
    max_length: int

    def check(self, item: GlobalParameterBudget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalParameterBudgetSummaryLengthRule:
    max_length: int

    def check(self, item: GlobalParameterBudget) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalParameterBudgetValidator:
    """Runs every rule of a global parameter budget."""

    rules: list[GlobalParameterBudgetRule]

    def validate(self, item: GlobalParameterBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalParameterBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalParameterBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_parameter_budget_validator() -> GlobalParameterBudgetValidator:
    return GlobalParameterBudgetValidator(
        rules=[GlobalParameterBudgetRequiredTitleRule(message="global parameter budget needs a value"), GlobalParameterBudgetCodeLengthRule(max_length=1000), GlobalParameterBudgetSummaryLengthRule(max_length=80)],
    )


@dataclass
class GlobalParameterBudgetView:
    """How screens and exports show a global parameter budget."""

    code: str
    title_text: str
    summary: str
    starts_at: str
    visible_text: str
    cost: str
    status_label: str


def to_global_parameter_budget_view(item: GlobalParameterBudget) -> GlobalParameterBudgetView:
    return GlobalParameterBudgetView(
        code=item.code,
        title_text=item.title,
        summary=item.summary,
        starts_at=str(item.starts_at),
        visible_text=f"{item.visible}",
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_parameter_budget_views(items: list[GlobalParameterBudget]) -> list[GlobalParameterBudgetView]:
    views: list[GlobalParameterBudgetView] = []
    for item in items:
        views.append(to_global_parameter_budget_view(item))
    return views


def sum_global_parameter_budget_view(view: GlobalParameterBudgetView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_cost = float(view.cost)
    return float(parsed_starts_at) + parsed_cost


@dataclass
class GlobalParameterBudgetReport:
    """Totals of global parameter budgets by title."""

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


def build_global_parameter_budget_report(
    title: str,
    items: list[GlobalParameterBudget],
    clock: Clock,
) -> GlobalParameterBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return GlobalParameterBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_parameter_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.69
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_global_parameter_budget(score: float) -> str:
    """Names the band a global parameter budget score falls in."""
    if score < 18.4:
        return "elevated"
    if score < 41.9:
        return "minimal"
    return "critical"


def global_parameter_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 73955.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 73955.0:
            break
        spent += amount
        accepted += 1
    return accepted
