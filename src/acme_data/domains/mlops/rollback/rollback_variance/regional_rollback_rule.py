"""Regional rollback rules: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class RegionalRollbackRuleStatus(StrEnum):
    """Where a regional rollback rule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RegionalRollbackRule:
    """A regional rollback rule. Its code is unique within a tenant."""

    code: str
    label: str
    starts_at: int
    description: str
    score: float
    drift: float
    rate: float
    status: RegionalRollbackRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalRollbackRuleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RegionalRollbackRuleStatus) -> bool:
        match self.status:
            case RegionalRollbackRuleStatus.OPEN:
                match next_:
                    case RegionalRollbackRuleStatus.ARCHIVED:
                        return True
                return False
            case RegionalRollbackRuleStatus.IN_REVIEW:
                match next_:
                    case RegionalRollbackRuleStatus.RESOLVED:
                        return True
                return False
            case RegionalRollbackRuleStatus.RESOLVED:
                return next_ == RegionalRollbackRuleStatus.REOPENED or next_ == RegionalRollbackRuleStatus.ARCHIVED
            case RegionalRollbackRuleStatus.REOPENED:
                match next_:
                    case RegionalRollbackRuleStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalRollbackRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional rollback rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'regional rollback rule'} {self.code}"

    def projected_volume(self) -> float:
        return round(self.score - self.drift, 2)

    def copy(self) -> RegionalRollbackRule:
        return RegionalRollbackRule(
            code=self.code,
            label=self.label,
            starts_at=self.starts_at,
            description=self.description,
            score=self.score,
            drift=self.drift,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_rollback_rule(code: str, label: str) -> RegionalRollbackRule:
    """Starts a regional rollback rule in status open."""
    return RegionalRollbackRule(
        code=code,
        label=label,
        starts_at=0,
        description="",
        score=0.0,
        drift=0.0,
        rate=0.0,
        status=RegionalRollbackRuleStatus.OPEN,
    )


class RegionalRollbackRuleRule(Protocol):
    """A rule a regional rollback rule must pass. Check returns its problems, or none."""

    def check(self, item: RegionalRollbackRule) -> list[str]: ...


@dataclass
class RegionalRollbackRuleScoreRangeRule:
    min: float
    max: float

    def check(self, item: RegionalRollbackRule) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class RegionalRollbackRuleLabelLengthRule:
    max_length: int

    def check(self, item: RegionalRollbackRule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalRollbackRuleRateRangeRule:
    min: float
    max: float

    def check(self, item: RegionalRollbackRule) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class RegionalRollbackRuleStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: RegionalRollbackRule) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalRollbackRuleAllowedLabelRule:
    allowed: list[str]

    def check(self, item: RegionalRollbackRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is blocked"]
        return []


@dataclass
class RegionalRollbackRuleValidator:
    """Runs every rule of a regional rollback rule."""

    rules: list[RegionalRollbackRuleRule]

    def validate(self, item: RegionalRollbackRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalRollbackRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalRollbackRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_rollback_rule_validator() -> RegionalRollbackRuleValidator:
    return RegionalRollbackRuleValidator(
        rules=[RegionalRollbackRuleScoreRangeRule(min=0.2, max=2533.1), RegionalRollbackRuleLabelLengthRule(max_length=3600), RegionalRollbackRuleRateRangeRule(min=1.1, max=279.3), RegionalRollbackRuleStartsAtRangeRule(min=64, max=1000), RegionalRollbackRuleAllowedLabelRule(allowed=["scheduled", "rolling", "default"])],
    )


@dataclass
class RegionalRollbackRuleView:
    """How screens and exports show a regional rollback rule."""

    code: str
    label_text: str
    starts_at_text: str
    description_text: str
    score: str
    drift: str
    rate: str
    status_label: str


def to_regional_rollback_rule_view(item: RegionalRollbackRule) -> RegionalRollbackRuleView:
    return RegionalRollbackRuleView(
        code=item.code,
        label_text=truncate(item.label, 64),
        starts_at_text=str(item.starts_at),
        description_text=truncate(item.description, 40),
        score=format(item.score, ".2f"),
        drift=format(item.drift, ".2f"),
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_rollback_rule_views(items: list[RegionalRollbackRule]) -> list[RegionalRollbackRuleView]:
    views: list[RegionalRollbackRuleView] = []
    for item in items:
        views.append(to_regional_rollback_rule_view(item))
    return views


def sum_regional_rollback_rule_view(view: RegionalRollbackRuleView) -> float:
    parsed_starts_at = int(view.starts_at_text)
    parsed_score = float(view.score)
    parsed_drift = float(view.drift)
    return float(parsed_starts_at) + parsed_score + parsed_drift


def regional_rollback_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.37
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def regional_rollback_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 44975.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 44975.0:
            break
        spent += amount
        accepted += 1
    return accepted


def regional_rollback_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def regional_rollback_rule_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
