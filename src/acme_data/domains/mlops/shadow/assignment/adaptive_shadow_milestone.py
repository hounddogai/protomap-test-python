"""Adaptive shadow milestones: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class AdaptiveShadowMilestoneStatus(StrEnum):
    """Where a adaptive shadow milestone is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AdaptiveShadowMilestone:
    """A adaptive shadow milestone. Its code is unique within a tenant."""

    code: str
    title: str
    external_ref: str
    attempts: int
    approved: bool
    name: str
    status: AdaptiveShadowMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveShadowMilestoneStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveShadowMilestoneStatus) -> bool:
        match self.status:
            case AdaptiveShadowMilestoneStatus.CREATED:
                return next_ == AdaptiveShadowMilestoneStatus.VALIDATED or next_ == AdaptiveShadowMilestoneStatus.RETIRED
            case AdaptiveShadowMilestoneStatus.VALIDATED:
                match next_:
                    case AdaptiveShadowMilestoneStatus.RETIRED:
                        return True
                return False
            case AdaptiveShadowMilestoneStatus.PUBLISHED:
                return next_ == AdaptiveShadowMilestoneStatus.RETIRED
        return False

    def move_to(self, next_: AdaptiveShadowMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive shadow milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.attempts)

    def copy(self) -> AdaptiveShadowMilestone:
        return AdaptiveShadowMilestone(
            code=self.code,
            title=self.title,
            external_ref=self.external_ref,
            attempts=self.attempts,
            approved=self.approved,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_shadow_milestone(code: str, title: str) -> AdaptiveShadowMilestone:
    """Starts a adaptive shadow milestone in status created."""
    return AdaptiveShadowMilestone(
        code=code,
        title=title,
        external_ref="",
        attempts=0,
        approved=False,
        name="",
        status=AdaptiveShadowMilestoneStatus.CREATED,
    )


class AdaptiveShadowMilestoneRule(Protocol):
    """A rule a adaptive shadow milestone must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveShadowMilestone) -> list[str]: ...


@dataclass
class AdaptiveShadowMilestoneRequiredExternalRefRule:
    message: str

    def check(self, item: AdaptiveShadowMilestone) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveShadowMilestoneAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveShadowMilestone) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveShadowMilestoneRequiredTitleRule:
    message: str

    def check(self, item: AdaptiveShadowMilestone) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveShadowMilestoneRequiredNameRule:
    message: str

    def check(self, item: AdaptiveShadowMilestone) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveShadowMilestoneValidator:
    """Runs every rule of a adaptive shadow milestone."""

    rules: list[AdaptiveShadowMilestoneRule]

    def validate(self, item: AdaptiveShadowMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveShadowMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveShadowMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_shadow_milestone_validator() -> AdaptiveShadowMilestoneValidator:
    return AdaptiveShadowMilestoneValidator(
        rules=[AdaptiveShadowMilestoneRequiredExternalRefRule(message="adaptive shadow milestone needs this field"), AdaptiveShadowMilestoneAttemptsRangeRule(min=1000, max=3600), AdaptiveShadowMilestoneRequiredTitleRule(message="adaptive shadow milestone needs an entry"), AdaptiveShadowMilestoneRequiredNameRule(message="adaptive shadow milestone needs a value")],
    )


class AdaptiveShadowMilestoneStep(Protocol):
    """One step of the adaptive shadow milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveShadowMilestone, value: float) -> float: ...


@dataclass
class RoundingAdaptiveShadowMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveShadowMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentAdaptiveShadowMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveShadowMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredAdaptiveShadowMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveShadowMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleAdaptiveShadowMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: AdaptiveShadowMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapAdaptiveShadowMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveShadowMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedAdaptiveShadowMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveShadowMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveShadowMilestoneEngine:
    """Runs the adaptive shadow milestone steps in order and keeps a trace of each."""

    steps: list[AdaptiveShadowMilestoneStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveShadowMilestone) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveShadowMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_shadow_milestone_engine(flags: Registry) -> AdaptiveShadowMilestoneEngine:
    return AdaptiveShadowMilestoneEngine(
        steps=[RoundingAdaptiveShadowMilestoneAdjuster(step=0.1), PercentAdaptiveShadowMilestoneAdjuster(percent=-21.7), TieredAdaptiveShadowMilestoneAdjuster(bounds=[154.0, 3899.0], rates=[0.9, 1.17]), TitleAdaptiveShadowMilestoneAdjuster(factors={"online": 0.77}), CapAdaptiveShadowMilestoneAdjuster(cap=38836.0), FlaggedAdaptiveShadowMilestoneAdjuster(flags=flags, flag="adaptive-shadow-milestone-legacy", percent=-5.2)],
        trace=[],
        floor=4.2,
        ceiling=85498.8,
    )


@dataclass
class AdaptiveShadowMilestoneView:
    """How screens and exports show a adaptive shadow milestone."""

    code: str
    title_text: str
    external_ref: str
    attempts: str
    approved: str
    name: str
    status_label: str


def to_adaptive_shadow_milestone_view(item: AdaptiveShadowMilestone) -> AdaptiveShadowMilestoneView:
    return AdaptiveShadowMilestoneView(
        code=truncate(item.code, 40),
        title_text=truncate(item.title, 64),
        external_ref=truncate(item.external_ref, 40),
        attempts=str(item.attempts),
        approved=f"{item.approved}",
        name=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_shadow_milestone_views(items: list[AdaptiveShadowMilestone]) -> list[AdaptiveShadowMilestoneView]:
    views: list[AdaptiveShadowMilestoneView] = []
    for item in items:
        views.append(to_adaptive_shadow_milestone_view(item))
    return views


def sum_adaptive_shadow_milestone_view(view: AdaptiveShadowMilestoneView) -> float:
    parsed_attempts = int(view.attempts)
    return float(parsed_attempts)


def adaptive_shadow_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 89352.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 89352.0:
            break
        spent += amount
        accepted += 1
    return accepted


def adaptive_shadow_milestone_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def adaptive_shadow_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
