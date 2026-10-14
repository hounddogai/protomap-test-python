"""Weighted profile budgets: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class WeightedProfileBudgetStatus(StrEnum):
    """Where a weighted profile budget is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WeightedProfileBudget:
    """The record of a weighted profile budget and its current status."""

    code: str
    title: str
    schema_version: int
    capacity: int
    row_count: int
    weight: float
    ceiling: float
    label: str
    updated_at: int
    status: WeightedProfileBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedProfileBudgetStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedProfileBudgetStatus) -> bool:
        match self.status:
            case WeightedProfileBudgetStatus.CREATED:
                return next_ == WeightedProfileBudgetStatus.VALIDATED or next_ == WeightedProfileBudgetStatus.RETIRED
            case WeightedProfileBudgetStatus.VALIDATED:
                return next_ == WeightedProfileBudgetStatus.PUBLISHED
            case WeightedProfileBudgetStatus.PUBLISHED:
                return next_ == WeightedProfileBudgetStatus.RETIRED
        return False

    def move_to(self, next_: WeightedProfileBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted profile budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'weighted profile budget'} {self.code}"

    def weighted_total(self) -> float:
        return round(float(self.updated_at) + float(self.capacity), 2)

    def copy(self) -> WeightedProfileBudget:
        return WeightedProfileBudget(
            code=self.code,
            title=self.title,
            schema_version=self.schema_version,
            capacity=self.capacity,
            row_count=self.row_count,
            weight=self.weight,
            ceiling=self.ceiling,
            label=self.label,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_profile_budget(code: str, title: str) -> WeightedProfileBudget:
    """Starts a weighted profile budget in status created."""
    return WeightedProfileBudget(
        code=code,
        title=title,
        schema_version=0,
        capacity=0,
        row_count=0,
        weight=0.0,
        ceiling=0.0,
        label="",
        updated_at=0,
        status=WeightedProfileBudgetStatus.CREATED,
    )


class WeightedProfileBudgetRule(Protocol):
    """A rule a weighted profile budget must pass. Check returns its problems, or none."""

    def check(self, item: WeightedProfileBudget) -> list[str]: ...


@dataclass
class WeightedProfileBudgetAllowedCodeRule:
    allowed: list[str]

    def check(self, item: WeightedProfileBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class WeightedProfileBudgetCodePrefixRule:
    prefix: str

    def check(self, item: WeightedProfileBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedProfileBudgetWeightRangeRule:
    min: float
    max: float

    def check(self, item: WeightedProfileBudget) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedProfileBudgetValidator:
    """Runs every rule of a weighted profile budget."""

    rules: list[WeightedProfileBudgetRule]

    def validate(self, item: WeightedProfileBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedProfileBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedProfileBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_profile_budget_validator() -> WeightedProfileBudgetValidator:
    return WeightedProfileBudgetValidator(
        rules=[WeightedProfileBudgetAllowedCodeRule(allowed=[]), WeightedProfileBudgetCodePrefixRule(prefix="X"), WeightedProfileBudgetWeightRangeRule(min=6.6, max=3809.9)],
    )


@dataclass
class WeightedProfileBudgetView:
    """How screens and exports show a weighted profile budget."""

    code: str
    title: str
    schema_version: str
    capacity: str
    row_count: str
    weight: str
    ceiling_text: str
    label: str
    updated_at_text: str
    status_label: str


def to_weighted_profile_budget_view(item: WeightedProfileBudget) -> WeightedProfileBudgetView:
    return WeightedProfileBudgetView(
        code=item.code,
        title=truncate(item.title, 80),
        schema_version=str(item.schema_version),
        capacity=str(item.capacity),
        row_count=str(item.row_count),
        weight=format(item.weight, ".2f"),
        ceiling_text=format(item.ceiling, ".2f"),
        label=item.label,
        updated_at_text=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_profile_budget_views(items: list[WeightedProfileBudget]) -> list[WeightedProfileBudgetView]:
    views: list[WeightedProfileBudgetView] = []
    for item in items:
        views.append(to_weighted_profile_budget_view(item))
    return views


def sum_weighted_profile_budget_view(view: WeightedProfileBudgetView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_capacity = int(view.capacity)
    parsed_row_count = int(view.row_count)
    return float(parsed_schema_version) + float(parsed_capacity) + float(parsed_row_count)


def normalize_weighted_profile_budget_code(code: str) -> str:
    """Puts a weighted profile budget code in its canonical WPB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WPB-"):
        return clean
    return f"WPB-{clean.replace(' ', '-')}"


def weighted_profile_budget_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def probe_weighted_profile_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-profile-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def weighted_profile_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 13422.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 13422.0:
            break
        spent += amount
        accepted += 1
    return accepted
