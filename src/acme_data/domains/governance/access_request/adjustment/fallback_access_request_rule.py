"""Fallback access request rules: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.text import normalize


class FallbackAccessRequestRuleStatus(StrEnum):
    """Where a fallback access request rule is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FallbackAccessRequestRule:
    """The record of a fallback access request rule and its current status."""

    code: str
    name: str
    updated_at: int
    tags: list[str]
    floor_value: float
    description: str
    external_ref: str
    status: FallbackAccessRequestRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackAccessRequestRuleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FallbackAccessRequestRuleStatus) -> bool:
        match self.status:
            case FallbackAccessRequestRuleStatus.PLANNED:
                match next_:
                    case FallbackAccessRequestRuleStatus.SCHEDULED | FallbackAccessRequestRuleStatus.IN_PROGRESS:
                        return True
                return False
            case FallbackAccessRequestRuleStatus.SCHEDULED:
                return next_ == FallbackAccessRequestRuleStatus.IN_PROGRESS or next_ == FallbackAccessRequestRuleStatus.COMPLETED
            case FallbackAccessRequestRuleStatus.IN_PROGRESS:
                return next_ == FallbackAccessRequestRuleStatus.CANCELLED
            case FallbackAccessRequestRuleStatus.COMPLETED:
                match next_:
                    case FallbackAccessRequestRuleStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackAccessRequestRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback access request rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_exposure(self) -> float:
        return round(float(self.updated_at) + self.floor_value, 2)

    def copy(self) -> FallbackAccessRequestRule:
        return FallbackAccessRequestRule(
            code=self.code,
            name=self.name,
            updated_at=self.updated_at,
            tags=self.tags,
            floor_value=self.floor_value,
            description=self.description,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_fallback_access_request_rule(code: str, name: str) -> FallbackAccessRequestRule:
    """Starts a fallback access request rule in status planned."""
    return FallbackAccessRequestRule(
        code=code,
        name=name,
        updated_at=0,
        tags=[],
        floor_value=0.0,
        description="",
        external_ref="",
        status=FallbackAccessRequestRuleStatus.PLANNED,
    )


class FallbackAccessRequestRuleRule(Protocol):
    """A rule a fallback access request rule must pass. Check returns its problems, or none."""

    def check(self, item: FallbackAccessRequestRule) -> list[str]: ...


@dataclass
class FallbackAccessRequestRuleNameLengthRule:
    max_length: int

    def check(self, item: FallbackAccessRequestRule) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackAccessRequestRuleTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: FallbackAccessRequestRule) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class FallbackAccessRequestRuleUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: FallbackAccessRequestRule) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackAccessRequestRuleDescriptionLengthRule:
    max_length: int

    def check(self, item: FallbackAccessRequestRule) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackAccessRequestRuleFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: FallbackAccessRequestRule) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class FallbackAccessRequestRuleValidator:
    """Runs every rule of a fallback access request rule."""

    rules: list[FallbackAccessRequestRuleRule]

    def validate(self, item: FallbackAccessRequestRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackAccessRequestRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackAccessRequestRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_access_request_rule_validator() -> FallbackAccessRequestRuleValidator:
    return FallbackAccessRequestRuleValidator(
        rules=[FallbackAccessRequestRuleNameLengthRule(max_length=32), FallbackAccessRequestRuleTagsLimitRule(max_count=80, banned=[]), FallbackAccessRequestRuleUpdatedAtRangeRule(min=80, max=1000), FallbackAccessRequestRuleDescriptionLengthRule(max_length=255), FallbackAccessRequestRuleFloorValueRangeRule(min=4.5, max=4904.7)],
    )


class FallbackAccessRequestRuleStep(Protocol):
    """One step of the fallback access request rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackAccessRequestRule, value: float) -> float: ...


@dataclass
class NameFallbackAccessRequestRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: FallbackAccessRequestRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FallbackAccessRequestRuleFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: FallbackAccessRequestRule, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class CapFallbackAccessRequestRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackAccessRequestRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FallbackAccessRequestRuleEngine:
    """Runs the fallback access request rule steps in order and keeps a trace of each."""

    steps: list[FallbackAccessRequestRuleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackAccessRequestRule) -> float:
        current = item.effective_exposure()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackAccessRequestRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_access_request_rule_engine() -> FallbackAccessRequestRuleEngine:
    return FallbackAccessRequestRuleEngine(
        steps=[NameFallbackAccessRequestRuleAdjuster(factors={"east": 1.3}), FallbackAccessRequestRuleFloorValueOffsetAdjuster(weight=0.4), CapFallbackAccessRequestRuleAdjuster(cap=46647.0)],
        trace=[],
        floor=2.3,
        ceiling=91575.7,
    )


def classify_fallback_access_request_rule(score: float) -> str:
    """Names the band a fallback access request rule score falls in."""
    if score < 56.6:
        return "medium"
    if score < 56.8:
        return "minimal"
    if score < 64.1:
        return "critical"
    return "high"


def fallback_access_request_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 90996.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 90996.0:
            break
        spent += amount
        accepted += 1
    return accepted


def fallback_access_request_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400
