"""Global incident baselines: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class GlobalIncidentBaselineStatus(StrEnum):
    """Where a global incident baseline is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GlobalIncidentBaseline:
    """A global incident baseline as the incident team keeps it."""

    code: str
    label: str
    retries: int
    priority: int
    drift: float
    approved: bool
    unit: str
    status: GlobalIncidentBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalIncidentBaselineStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalIncidentBaselineStatus) -> bool:
        match self.status:
            case GlobalIncidentBaselineStatus.CREATED:
                return next_ == GlobalIncidentBaselineStatus.VALIDATED or next_ == GlobalIncidentBaselineStatus.PUBLISHED
            case GlobalIncidentBaselineStatus.VALIDATED:
                return next_ == GlobalIncidentBaselineStatus.PUBLISHED or next_ == GlobalIncidentBaselineStatus.RETIRED
            case GlobalIncidentBaselineStatus.PUBLISHED:
                match next_:
                    case GlobalIncidentBaselineStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalIncidentBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global incident baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_load(self) -> float:
        return round(self.drift - float(self.priority), 2)

    def copy(self) -> GlobalIncidentBaseline:
        return GlobalIncidentBaseline(
            code=self.code,
            label=self.label,
            retries=self.retries,
            priority=self.priority,
            drift=self.drift,
            approved=self.approved,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_global_incident_baseline(code: str, label: str) -> GlobalIncidentBaseline:
    """Starts a global incident baseline in status created."""
    return GlobalIncidentBaseline(
        code=code,
        label=label,
        retries=0,
        priority=0,
        drift=0.0,
        approved=False,
        unit="",
        status=GlobalIncidentBaselineStatus.CREATED,
    )


class GlobalIncidentBaselineRule(Protocol):
    """A rule a global incident baseline must pass. Check returns its problems, or none."""

    def check(self, item: GlobalIncidentBaseline) -> list[str]: ...


@dataclass
class GlobalIncidentBaselineAllowedUnitRule:
    allowed: list[str]

    def check(self, item: GlobalIncidentBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.unit) in self.allowed:
            return [f"unit {item.unit} is blocked"]
        return []


@dataclass
class GlobalIncidentBaselineRequiredCodeRule:
    message: str

    def check(self, item: GlobalIncidentBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalIncidentBaselineLabelLengthRule:
    max_length: int

    def check(self, item: GlobalIncidentBaseline) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalIncidentBaselineUnitLengthRule:
    max_length: int

    def check(self, item: GlobalIncidentBaseline) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalIncidentBaselineDriftRangeRule:
    min: float
    max: float

    def check(self, item: GlobalIncidentBaseline) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class GlobalIncidentBaselineValidator:
    """Runs every rule of a global incident baseline."""

    rules: list[GlobalIncidentBaselineRule]

    def validate(self, item: GlobalIncidentBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalIncidentBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalIncidentBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_incident_baseline_validator() -> GlobalIncidentBaselineValidator:
    return GlobalIncidentBaselineValidator(
        rules=[GlobalIncidentBaselineAllowedUnitRule(allowed=["pending"]), GlobalIncidentBaselineRequiredCodeRule(message="global incident baseline needs an entry"), GlobalIncidentBaselineLabelLengthRule(max_length=80), GlobalIncidentBaselineUnitLengthRule(max_length=1000), GlobalIncidentBaselineDriftRangeRule(min=5.4, max=3661.3)],
    )


def global_incident_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def global_incident_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.73
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def global_incident_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 71869.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 71869.0:
            break
        spent += amount
        accepted += 1
    return accepted
