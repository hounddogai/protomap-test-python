"""Connector plans: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ConnectorPlanStatus(StrEnum):
    """Where a connector plan is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ConnectorPlan:
    """A connector plan. Its code is unique within a tenant."""

    code: str
    name: str
    visible: bool
    country: str
    freshness_hours: int
    maximum: float
    sequence: int
    weight: float
    status: ConnectorPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorPlanStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ConnectorPlanStatus) -> bool:
        match self.status:
            case ConnectorPlanStatus.PROPOSED:
                return next_ == ConnectorPlanStatus.REJECTED or next_ == ConnectorPlanStatus.WITHDRAWN
            case ConnectorPlanStatus.APPROVED:
                match next_:
                    case ConnectorPlanStatus.REJECTED | ConnectorPlanStatus.WITHDRAWN:
                        return True
                return False
            case ConnectorPlanStatus.REJECTED:
                match next_:
                    case ConnectorPlanStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ConnectorPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_total(self) -> float:
        return round(float(self.freshness_hours) - self.maximum, 2)

    def copy(self) -> ConnectorPlan:
        return ConnectorPlan(
            code=self.code,
            name=self.name,
            visible=self.visible,
            country=self.country,
            freshness_hours=self.freshness_hours,
            maximum=self.maximum,
            sequence=self.sequence,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_connector_plan(code: str, name: str) -> ConnectorPlan:
    """Starts a connector plan in status proposed."""
    return ConnectorPlan(
        code=code,
        name=name,
        visible=False,
        country="",
        freshness_hours=0,
        maximum=0.0,
        sequence=0,
        weight=0.0,
        status=ConnectorPlanStatus.PROPOSED,
    )


class ConnectorPlanRule(Protocol):
    """A rule a connector plan must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorPlan) -> list[str]: ...


@dataclass
class ConnectorPlanSequenceRangeRule:
    min: int
    max: int

    def check(self, item: ConnectorPlan) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConnectorPlanRequiredCountryRule:
    message: str

    def check(self, item: ConnectorPlan) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorPlanNameLengthRule:
    max_length: int

    def check(self, item: ConnectorPlan) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorPlanFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: ConnectorPlan) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConnectorPlanMaximumRangeRule:
    min: float
    max: float

    def check(self, item: ConnectorPlan) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class ConnectorPlanWeightRangeRule:
    min: float
    max: float

    def check(self, item: ConnectorPlan) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConnectorPlanValidator:
    """Runs every rule of a connector plan."""

    rules: list[ConnectorPlanRule]

    def validate(self, item: ConnectorPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConnectorPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_plan_validator() -> ConnectorPlanValidator:
    return ConnectorPlanValidator(
        rules=[ConnectorPlanSequenceRangeRule(min=255, max=86400), ConnectorPlanRequiredCountryRule(message="connector plan needs this field"), ConnectorPlanNameLengthRule(max_length=255), ConnectorPlanFreshnessHoursRangeRule(min=255, max=1000), ConnectorPlanMaximumRangeRule(min=6.0, max=1591.6), ConnectorPlanWeightRangeRule(min=3.6, max=410.6)],
    )


def connector_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def merge_connector_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def connector_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 67348.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 67348.0:
            break
        spent += amount
        accepted += 1
    return accepted


def connector_plan_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
