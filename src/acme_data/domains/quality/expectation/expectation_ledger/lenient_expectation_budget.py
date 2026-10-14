"""Lenient expectation budgets: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientExpectationBudgetStatus(StrEnum):
    """Where a lenient expectation budget is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LenientExpectationBudget:
    """The record of a lenient expectation budget and its current status."""

    code: str
    name: str
    source: str
    null_ratio: float
    retries: int
    ceiling: float
    description: str
    visible: bool
    status: LenientExpectationBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientExpectationBudgetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LenientExpectationBudgetStatus) -> bool:
        match self.status:
            case LenientExpectationBudgetStatus.PROPOSED:
                return next_ == LenientExpectationBudgetStatus.WITHDRAWN
            case LenientExpectationBudgetStatus.APPROVED:
                return next_ == LenientExpectationBudgetStatus.REJECTED or next_ == LenientExpectationBudgetStatus.WITHDRAWN
            case LenientExpectationBudgetStatus.REJECTED:
                return next_ == LenientExpectationBudgetStatus.WITHDRAWN
        return False

    def move_to(self, next_: LenientExpectationBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient expectation budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_total(self) -> float:
        return round(self.ceiling - self.null_ratio, 2)

    def copy(self) -> LenientExpectationBudget:
        return LenientExpectationBudget(
            code=self.code,
            name=self.name,
            source=self.source,
            null_ratio=self.null_ratio,
            retries=self.retries,
            ceiling=self.ceiling,
            description=self.description,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_lenient_expectation_budget(code: str, name: str) -> LenientExpectationBudget:
    """Starts a lenient expectation budget in status proposed."""
    return LenientExpectationBudget(
        code=code,
        name=name,
        source="",
        null_ratio=0.0,
        retries=0,
        ceiling=0.0,
        description="",
        visible=False,
        status=LenientExpectationBudgetStatus.PROPOSED,
    )


class LenientExpectationBudgetRule(Protocol):
    """A rule a lenient expectation budget must pass. Check returns its problems, or none."""

    def check(self, item: LenientExpectationBudget) -> list[str]: ...


@dataclass
class LenientExpectationBudgetAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: LenientExpectationBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is below minimum"]
        return []


@dataclass
class LenientExpectationBudgetCodePrefixRule:
    prefix: str

    def check(self, item: LenientExpectationBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientExpectationBudgetCodeLengthRule:
    max_length: int

    def check(self, item: LenientExpectationBudget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientExpectationBudgetValidator:
    """Runs every rule of a lenient expectation budget."""

    rules: list[LenientExpectationBudgetRule]

    def validate(self, item: LenientExpectationBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientExpectationBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientExpectationBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_expectation_budget_validator() -> LenientExpectationBudgetValidator:
    return LenientExpectationBudgetValidator(
        rules=[LenientExpectationBudgetAllowedDescriptionRule(allowed=[]), LenientExpectationBudgetCodePrefixRule(prefix="X"), LenientExpectationBudgetCodeLengthRule(max_length=1000)],
    )


@dataclass
class LenientExpectationBudgetView:
    """How screens and exports show a lenient expectation budget."""

    code: str
    name: str
    source: str
    null_ratio: str
    retries: str
    ceiling_text: str
    description: str
    visible: str
    status_label: str


def to_lenient_expectation_budget_view(item: LenientExpectationBudget) -> LenientExpectationBudgetView:
    return LenientExpectationBudgetView(
        code=item.code,
        name=item.name,
        source=item.source,
        null_ratio=format(item.null_ratio, ".2f"),
        retries=str(item.retries),
        ceiling_text=format(item.ceiling, ".2f"),
        description=item.description,
        visible=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_lenient_expectation_budget_views(
    items: list[LenientExpectationBudget],
) -> list[LenientExpectationBudgetView]:
    views: list[LenientExpectationBudgetView] = []
    for item in items:
        views.append(to_lenient_expectation_budget_view(item))
    return views


def sum_lenient_expectation_budget_view(view: LenientExpectationBudgetView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_retries = int(view.retries)
    parsed_ceiling = float(view.ceiling_text)
    return parsed_null_ratio + float(parsed_retries) + parsed_ceiling


@dataclass
class LenientExpectationBudgetReport:
    """Totals of lenient expectation budgets by source."""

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


def build_lenient_expectation_budget_report(
    title: str,
    items: list[LenientExpectationBudget],
    clock: Clock,
) -> LenientExpectationBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return LenientExpectationBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_expectation_budget_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_lenient_expectation_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_expectation_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.85
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def lenient_expectation_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 64786.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 64786.0:
            break
        spent += amount
        accepted += 1
    return accepted
