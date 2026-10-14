"""Regional measure budgets: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalMeasureBudgetStatus(StrEnum):
    """Where a regional measure budget is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalMeasureBudget:
    """A regional measure budget as the measure team keeps it."""

    code: str
    label: str
    margin: float
    timezone: str
    visible: bool
    attempts: int
    status: RegionalMeasureBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalMeasureBudgetStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalMeasureBudgetStatus) -> bool:
        match self.status:
            case RegionalMeasureBudgetStatus.IDLE:
                match next_:
                    case RegionalMeasureBudgetStatus.READY:
                        return True
                return False
            case RegionalMeasureBudgetStatus.WARMING:
                match next_:
                    case RegionalMeasureBudgetStatus.STOPPED:
                        return True
                return False
            case RegionalMeasureBudgetStatus.READY:
                return next_ == RegionalMeasureBudgetStatus.STOPPED
            case RegionalMeasureBudgetStatus.DRAINING:
                return next_ == RegionalMeasureBudgetStatus.STOPPED
        return False

    def move_to(self, next_: RegionalMeasureBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional measure budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'regional measure budget'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.attempts) * self.margin, 2)

    def copy(self) -> RegionalMeasureBudget:
        return RegionalMeasureBudget(
            code=self.code,
            label=self.label,
            margin=self.margin,
            timezone=self.timezone,
            visible=self.visible,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_measure_budget(code: str, label: str) -> RegionalMeasureBudget:
    """Starts a regional measure budget in status idle."""
    return RegionalMeasureBudget(
        code=code,
        label=label,
        margin=0.0,
        timezone="",
        visible=False,
        attempts=0,
        status=RegionalMeasureBudgetStatus.IDLE,
    )


class RegionalMeasureBudgetRule(Protocol):
    """A rule a regional measure budget must pass. Check returns its problems, or none."""

    def check(self, item: RegionalMeasureBudget) -> list[str]: ...


@dataclass
class RegionalMeasureBudgetRequiredCodeRule:
    message: str

    def check(self, item: RegionalMeasureBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalMeasureBudgetAllowedLabelRule:
    allowed: list[str]

    def check(self, item: RegionalMeasureBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is missing"]
        return []


@dataclass
class RegionalMeasureBudgetRequiredTimezoneRule:
    message: str

    def check(self, item: RegionalMeasureBudget) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalMeasureBudgetRequiredLabelRule:
    message: str

    def check(self, item: RegionalMeasureBudget) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalMeasureBudgetLabelLengthRule:
    max_length: int

    def check(self, item: RegionalMeasureBudget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalMeasureBudgetValidator:
    """Runs every rule of a regional measure budget."""

    rules: list[RegionalMeasureBudgetRule]

    def validate(self, item: RegionalMeasureBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalMeasureBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalMeasureBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_measure_budget_validator() -> RegionalMeasureBudgetValidator:
    return RegionalMeasureBudgetValidator(
        rules=[RegionalMeasureBudgetRequiredCodeRule(message="regional measure budget needs an entry"), RegionalMeasureBudgetAllowedLabelRule(allowed=["tiered", "regional", "weighted"]), RegionalMeasureBudgetRequiredTimezoneRule(message="regional measure budget needs an entry"), RegionalMeasureBudgetRequiredLabelRule(message="regional measure budget needs an entry"), RegionalMeasureBudgetLabelLengthRule(max_length=64)],
    )


@dataclass
class RegionalMeasureBudgetReport:
    """Totals of regional measure budgets by label."""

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


def build_regional_measure_budget_report(
    title: str,
    items: list[RegionalMeasureBudget],
    clock: Clock,
) -> RegionalMeasureBudgetReport:
    groups: dict[str, list[RegionalMeasureBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalMeasureBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return RegionalMeasureBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_regional_measure_budget_code(code: str) -> str:
    """Puts a regional measure budget code in its canonical RMB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RMB-"):
        return clean
    return f"RMB-{clean.replace(' ', '-')}"


def probe_regional_measure_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-measure-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
