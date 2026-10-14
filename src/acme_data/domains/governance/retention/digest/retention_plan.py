"""Retention plans: the record, its validation rules, reports, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.retention.estimate.retention_estimate import retention_estimate_weight
from acme_data.domains.governance.retention.estimate.rolling_retention_preference import RollingRetentionPreference
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RetentionPlanStatus(StrEnum):
    """Where a retention plan is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RetentionPlan:
    """One retention plan, with what the planners need to act on it."""

    code: str
    label: str
    rate: float
    watermark: int
    accuracy: float
    attempts: int
    summary: str
    sample_rate: float
    status: RetentionPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionPlanStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RetentionPlanStatus) -> bool:
        match self.status:
            case RetentionPlanStatus.PROPOSED:
                match next_:
                    case RetentionPlanStatus.APPROVED | RetentionPlanStatus.REJECTED:
                        return True
                return False
            case RetentionPlanStatus.APPROVED:
                match next_:
                    case RetentionPlanStatus.REJECTED | RetentionPlanStatus.WITHDRAWN:
                        return True
                return False
            case RetentionPlanStatus.REJECTED:
                match next_:
                    case RetentionPlanStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RetentionPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_value(self) -> float:
        return round(self.accuracy * self.rate, 2)

    def copy(self) -> RetentionPlan:
        return RetentionPlan(
            code=self.code,
            label=self.label,
            rate=self.rate,
            watermark=self.watermark,
            accuracy=self.accuracy,
            attempts=self.attempts,
            summary=self.summary,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_retention_plan(code: str, label: str) -> RetentionPlan:
    """Starts a retention plan in status proposed."""
    return RetentionPlan(
        code=code,
        label=label,
        rate=0.0,
        watermark=0,
        accuracy=0.0,
        attempts=0,
        summary="",
        sample_rate=0.0,
        status=RetentionPlanStatus.PROPOSED,
    )


class RetentionPlanRule(Protocol):
    """A rule a retention plan must pass. Check returns its problems, or none."""

    def check(self, item: RetentionPlan) -> list[str]: ...


@dataclass
class RetentionPlanRequiredLabelRule:
    message: str

    def check(self, item: RetentionPlan) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionPlanLabelLengthRule:
    max_length: int

    def check(self, item: RetentionPlan) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionPlanCodeLengthRule:
    max_length: int

    def check(self, item: RetentionPlan) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionPlanAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: RetentionPlan) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RetentionPlanAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RetentionPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class RetentionPlanAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: RetentionPlan) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RetentionPlanValidator:
    """Runs every rule of a retention plan."""

    rules: list[RetentionPlanRule]

    def validate(self, item: RetentionPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RetentionPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RetentionPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_retention_plan_validator() -> RetentionPlanValidator:
    return RetentionPlanValidator(
        rules=[RetentionPlanRequiredLabelRule(message="retention plan needs an entry"), RetentionPlanLabelLengthRule(max_length=86400), RetentionPlanCodeLengthRule(max_length=255), RetentionPlanAccuracyRangeRule(min=5.8, max=2080.6), RetentionPlanAllowedCodeRule(allowed=["lenient", "strict", "global"]), RetentionPlanAttemptsRangeRule(min=86400, max=86400)],
    )


@dataclass
class RetentionPlanReport:
    """Totals of retention plans by label."""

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


def build_retention_plan_report(title: str, items: list[RetentionPlan], clock: Clock) -> RetentionPlanReport:
    groups: dict[str, list[RetentionPlan]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RetentionPlan] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return RetentionPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_retention_plan_code(code: str) -> str:
    """Puts a retention plan code in its canonical RP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RP-"):
        return clean
    return f"RP-{clean.replace(' ', '-')}"


def retention_plan_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_rolling_retention_preferences_for_plan(items: list[RollingRetentionPreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_retention_plans_from_preference(items: list[RollingRetentionPreference]) -> list[RetentionPlan]:
    out: list[RetentionPlan] = []
    for item in items:
        derived = new_retention_plan(item.code + "-plan", item.label())
        out.append(derived)
    return out


def split_retention_plan(item: RetentionPlan) -> float:
    return retention_estimate_weight(7, True)
