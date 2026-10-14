"""Weighted query cost plans: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class WeightedQueryCostPlanStatus(StrEnum):
    """Where a weighted query cost plan is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WeightedQueryCostPlan:
    """A weighted query cost plan as the query cost team keeps it."""

    code: str
    title: str
    grace_days: int
    name: str
    active: bool
    freshness_hours: int
    window_days: int
    locale: str
    status: WeightedQueryCostPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedQueryCostPlanStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedQueryCostPlanStatus) -> bool:
        match self.status:
            case WeightedQueryCostPlanStatus.CREATED:
                match next_:
                    case WeightedQueryCostPlanStatus.PUBLISHED | WeightedQueryCostPlanStatus.RETIRED:
                        return True
                return False
            case WeightedQueryCostPlanStatus.VALIDATED:
                match next_:
                    case WeightedQueryCostPlanStatus.PUBLISHED:
                        return True
                return False
            case WeightedQueryCostPlanStatus.PUBLISHED:
                return next_ == WeightedQueryCostPlanStatus.RETIRED
        return False

    def move_to(self, next_: WeightedQueryCostPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted query cost plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'weighted query cost plan'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.grace_days) + float(self.window_days), 2)

    def copy(self) -> WeightedQueryCostPlan:
        return WeightedQueryCostPlan(
            code=self.code,
            title=self.title,
            grace_days=self.grace_days,
            name=self.name,
            active=self.active,
            freshness_hours=self.freshness_hours,
            window_days=self.window_days,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_weighted_query_cost_plan(code: str, title: str) -> WeightedQueryCostPlan:
    """Starts a weighted query cost plan in status created."""
    return WeightedQueryCostPlan(
        code=code,
        title=title,
        grace_days=0,
        name="",
        active=False,
        freshness_hours=0,
        window_days=0,
        locale="",
        status=WeightedQueryCostPlanStatus.CREATED,
    )


class WeightedQueryCostPlanRule(Protocol):
    """A rule a weighted query cost plan must pass. Check returns its problems, or none."""

    def check(self, item: WeightedQueryCostPlan) -> list[str]: ...


@dataclass
class WeightedQueryCostPlanCodeLengthRule:
    max_length: int

    def check(self, item: WeightedQueryCostPlan) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedQueryCostPlanRequiredCodeRule:
    message: str

    def check(self, item: WeightedQueryCostPlan) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedQueryCostPlanGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: WeightedQueryCostPlan) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedQueryCostPlanActiveGuardRule:
    limit: int

    def check(self, item: WeightedQueryCostPlan) -> list[str]:
        if item.active and item.grace_days > self.limit:
            return [f"grace days {item.grace_days} exceeds {self.limit} while active"]
        return []


@dataclass
class WeightedQueryCostPlanTitleLengthRule:
    max_length: int

    def check(self, item: WeightedQueryCostPlan) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedQueryCostPlanAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: WeightedQueryCostPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is stale"]
        return []


@dataclass
class WeightedQueryCostPlanValidator:
    """Runs every rule of a weighted query cost plan."""

    rules: list[WeightedQueryCostPlanRule]

    def validate(self, item: WeightedQueryCostPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedQueryCostPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedQueryCostPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_query_cost_plan_validator() -> WeightedQueryCostPlanValidator:
    return WeightedQueryCostPlanValidator(
        rules=[WeightedQueryCostPlanCodeLengthRule(max_length=120), WeightedQueryCostPlanRequiredCodeRule(message="weighted query cost plan needs an entry"), WeightedQueryCostPlanGraceDaysRangeRule(min=16, max=80), WeightedQueryCostPlanActiveGuardRule(limit=86400), WeightedQueryCostPlanTitleLengthRule(max_length=120), WeightedQueryCostPlanAllowedLocaleRule(allowed=["capped", "lenient"])],
    )


def weighted_query_cost_plan_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def weighted_query_cost_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.32
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_weighted_query_cost_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_weighted_query_cost_plan(score: float) -> str:
    """Names the band a weighted query cost plan score falls in."""
    if score < 22.4:
        return "elevated"
    if score < 41.7:
        return "low"
    if score < 58.8:
        return "watch"
    if score < 74.9:
        return "high"
    return "minimal"
