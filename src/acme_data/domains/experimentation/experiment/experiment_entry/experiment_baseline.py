"""Experiment baselines: the record, its validation rules, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExperimentBaselineStatus(StrEnum):
    """Where a experiment baseline is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ExperimentBaseline:
    """A experiment baseline. Its code is unique within a tenant."""

    code: str
    name: str
    row_count: int
    ends_at: int
    quantity: int
    status: ExperimentBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentBaselineStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ExperimentBaselineStatus) -> bool:
        match self.status:
            case ExperimentBaselineStatus.DRAFT:
                match next_:
                    case ExperimentBaselineStatus.ACTIVE:
                        return True
                return False
            case ExperimentBaselineStatus.PENDING:
                match next_:
                    case ExperimentBaselineStatus.ACTIVE:
                        return True
                return False
            case ExperimentBaselineStatus.ACTIVE:
                match next_:
                    case ExperimentBaselineStatus.SUSPENDED | ExperimentBaselineStatus.CLOSED:
                        return True
                return False
            case ExperimentBaselineStatus.SUSPENDED:
                return next_ == ExperimentBaselineStatus.CLOSED
        return False

    def move_to(self, next_: ExperimentBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_exposure(self) -> float:
        return round(float(self.row_count) + float(self.quantity), 2)

    def copy(self) -> ExperimentBaseline:
        return ExperimentBaseline(
            code=self.code,
            name=self.name,
            row_count=self.row_count,
            ends_at=self.ends_at,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_experiment_baseline(code: str, name: str) -> ExperimentBaseline:
    """Starts a experiment baseline in status draft."""
    return ExperimentBaseline(
        code=code,
        name=name,
        row_count=0,
        ends_at=0,
        quantity=0,
        status=ExperimentBaselineStatus.DRAFT,
    )


class ExperimentBaselineRule(Protocol):
    """A rule a experiment baseline must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentBaseline) -> list[str]: ...


@dataclass
class ExperimentBaselineQuantityRangeRule:
    min: int
    max: int

    def check(self, item: ExperimentBaseline) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class ExperimentBaselineRequiredCodeRule:
    message: str

    def check(self, item: ExperimentBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentBaselineCodePrefixRule:
    prefix: str

    def check(self, item: ExperimentBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExperimentBaselineValidator:
    """Runs every rule of a experiment baseline."""

    rules: list[ExperimentBaselineRule]

    def validate(self, item: ExperimentBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExperimentBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_baseline_validator() -> ExperimentBaselineValidator:
    return ExperimentBaselineValidator(
        rules=[ExperimentBaselineQuantityRangeRule(min=255, max=86400), ExperimentBaselineRequiredCodeRule(message="experiment baseline needs a value"), ExperimentBaselineCodePrefixRule(prefix="OPS")],
    )


@dataclass
class ExperimentBaselineReport:
    """Totals of experiment baselines by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_experiment_baseline_report(
    title: str,
    items: list[ExperimentBaseline],
    clock: Clock,
) -> ExperimentBaselineReport:
    groups: dict[str, list[ExperimentBaseline]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExperimentBaseline] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return ExperimentBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def experiment_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def experiment_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 68866.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 68866.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_experiment_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_experiment_baseline(score: float) -> str:
    """Names the band a experiment baseline score falls in."""
    if score < 4.1:
        return "medium"
    if score < 65.6:
        return "elevated"
    return "ok"
