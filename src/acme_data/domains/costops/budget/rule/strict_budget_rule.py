"""Strict budget rules: the record, its views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictBudgetRuleStatus(StrEnum):
    """Where a strict budget rule is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StrictBudgetRule:
    """A strict budget rule. Its code is unique within a tenant."""

    code: str
    label: str
    summary: str
    window_days: int
    batch_size: int
    amount: float
    retries: int
    feature_name: str
    unit: str
    status: StrictBudgetRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictBudgetRuleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StrictBudgetRuleStatus) -> bool:
        match self.status:
            case StrictBudgetRuleStatus.PLANNED:
                return next_ == StrictBudgetRuleStatus.COMPLETED or next_ == StrictBudgetRuleStatus.CANCELLED
            case StrictBudgetRuleStatus.SCHEDULED:
                return next_ == StrictBudgetRuleStatus.IN_PROGRESS
            case StrictBudgetRuleStatus.IN_PROGRESS:
                return next_ == StrictBudgetRuleStatus.COMPLETED or next_ == StrictBudgetRuleStatus.CANCELLED
            case StrictBudgetRuleStatus.COMPLETED:
                return next_ == StrictBudgetRuleStatus.CANCELLED
        return False

    def move_to(self, next_: StrictBudgetRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict budget rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_value(self) -> float:
        return round(float(self.window_days) * float(self.batch_size), 2)

    def copy(self) -> StrictBudgetRule:
        return StrictBudgetRule(
            code=self.code,
            label=self.label,
            summary=self.summary,
            window_days=self.window_days,
            batch_size=self.batch_size,
            amount=self.amount,
            retries=self.retries,
            feature_name=self.feature_name,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_strict_budget_rule(code: str, label: str) -> StrictBudgetRule:
    """Starts a strict budget rule in status planned."""
    return StrictBudgetRule(
        code=code,
        label=label,
        summary="",
        window_days=0,
        batch_size=0,
        amount=0.0,
        retries=0,
        feature_name="",
        unit="",
        status=StrictBudgetRuleStatus.PLANNED,
    )


@dataclass
class StrictBudgetRuleView:
    """How screens and exports show a strict budget rule."""

    code: str
    label: str
    summary_text: str
    window_days: str
    batch_size_text: str
    amount: str
    retries_text: str
    feature_name: str
    unit: str
    status_label: str


def to_strict_budget_rule_view(item: StrictBudgetRule) -> StrictBudgetRuleView:
    return StrictBudgetRuleView(
        code=truncate(item.code, 120),
        label=item.label,
        summary_text=item.summary,
        window_days=str(item.window_days),
        batch_size_text=str(item.batch_size),
        amount=format(item.amount, ".2f"),
        retries_text=str(item.retries),
        feature_name=truncate(item.feature_name, 120),
        unit=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_strict_budget_rule_views(items: list[StrictBudgetRule]) -> list[StrictBudgetRuleView]:
    views: list[StrictBudgetRuleView] = []
    for item in items:
        views.append(to_strict_budget_rule_view(item))
    return views


def sum_strict_budget_rule_view(view: StrictBudgetRuleView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_batch_size = int(view.batch_size_text)
    parsed_amount = float(view.amount)
    return float(parsed_window_days) + float(parsed_batch_size) + parsed_amount


@dataclass
class StrictBudgetRuleReport:
    """Totals of strict budget rules by unit."""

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


def build_strict_budget_rule_report(
    title: str,
    items: list[StrictBudgetRule],
    clock: Clock,
) -> StrictBudgetRuleReport:
    groups: dict[str, list[StrictBudgetRule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictBudgetRule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return StrictBudgetRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_strict_budget_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def strict_budget_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.16
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def strict_budget_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 32853.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 32853.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_strict_budget_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-budget-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
