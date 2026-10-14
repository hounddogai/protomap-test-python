"""Check run milestones: the record, its validation rules, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.variance.expectation_variance import ExpectationVariance
from acme_data.domains.quality.expectation.variance.weighted_expectation_agreement import (
    weighted_expectation_agreement_bucket,
)
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class CheckRunMilestoneStatus(StrEnum):
    """Where a check run milestone is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CheckRunMilestone:
    """One check run milestone, with what the planners need to act on it."""

    code: str
    label: str
    floor_value: float
    discount: float
    model_id: str
    attributes: dict[str, str]
    priority: int
    status: CheckRunMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunMilestoneStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CheckRunMilestoneStatus) -> bool:
        match self.status:
            case CheckRunMilestoneStatus.IDLE:
                match next_:
                    case CheckRunMilestoneStatus.WARMING:
                        return True
                return False
            case CheckRunMilestoneStatus.WARMING:
                return next_ == CheckRunMilestoneStatus.READY or next_ == CheckRunMilestoneStatus.DRAINING
            case CheckRunMilestoneStatus.READY:
                return next_ == CheckRunMilestoneStatus.DRAINING or next_ == CheckRunMilestoneStatus.STOPPED
            case CheckRunMilestoneStatus.DRAINING:
                return next_ == CheckRunMilestoneStatus.STOPPED
        return False

    def move_to(self, next_: CheckRunMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'check run milestone'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_volume(self) -> float:
        return round(self.discount * float(self.priority), 2)

    def copy(self) -> CheckRunMilestone:
        return CheckRunMilestone(
            code=self.code,
            label=self.label,
            floor_value=self.floor_value,
            discount=self.discount,
            model_id=self.model_id,
            attributes=self.attributes,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_check_run_milestone(code: str, label: str) -> CheckRunMilestone:
    """Starts a check run milestone in status idle."""
    return CheckRunMilestone(
        code=code,
        label=label,
        floor_value=0.0,
        discount=0.0,
        model_id="",
        attributes={},
        priority=0,
        status=CheckRunMilestoneStatus.IDLE,
    )


class CheckRunMilestoneRule(Protocol):
    """A rule a check run milestone must pass. Check returns its problems, or none."""

    def check(self, item: CheckRunMilestone) -> list[str]: ...


@dataclass
class CheckRunMilestonePriorityRangeRule:
    min: int
    max: int

    def check(self, item: CheckRunMilestone) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CheckRunMilestoneRequiredLabelRule:
    message: str

    def check(self, item: CheckRunMilestone) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunMilestoneRequiredCodeRule:
    message: str

    def check(self, item: CheckRunMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: CheckRunMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunMilestoneValidator:
    """Runs every rule of a check run milestone."""

    rules: list[CheckRunMilestoneRule]

    def validate(self, item: CheckRunMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CheckRunMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CheckRunMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_check_run_milestone_validator() -> CheckRunMilestoneValidator:
    return CheckRunMilestoneValidator(
        rules=[CheckRunMilestonePriorityRangeRule(min=1000, max=86400), CheckRunMilestoneRequiredLabelRule(message="check run milestone needs this field"), CheckRunMilestoneRequiredCodeRule(message="check run milestone needs a value"), CheckRunMilestoneCodeLengthRule(max_length=86400)],
    )


class CheckRunMilestoneAdjuster(Protocol):
    """One step of the check run milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CheckRunMilestone, value: float) -> float: ...


@dataclass
class RoundingCheckRunMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CheckRunMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelCheckRunMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: CheckRunMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapCheckRunMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CheckRunMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumCheckRunMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CheckRunMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentCheckRunMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CheckRunMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedCheckRunMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CheckRunMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CheckRunMilestoneEngine:
    """Runs the check run milestone steps in order and keeps a trace of each."""

    steps: list[CheckRunMilestoneAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CheckRunMilestone) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[CheckRunMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_check_run_milestone_engine(flags: Registry) -> CheckRunMilestoneEngine:
    return CheckRunMilestoneEngine(
        steps=[RoundingCheckRunMilestoneAdjuster(step=0.1), LabelCheckRunMilestoneAdjuster(factors={"retail": 1.22, "online": 0.79, "west": 0.81}), CapCheckRunMilestoneAdjuster(cap=592.0), MinimumCheckRunMilestoneAdjuster(minimum=17.4), PercentCheckRunMilestoneAdjuster(percent=0.1), FlaggedCheckRunMilestoneAdjuster(flags=flags, flag="check-run-milestone-tiered", percent=3.0)],
        trace=[],
        floor=0.7,
        ceiling=37240.5,
    )


@dataclass
class CheckRunMilestoneView:
    """How screens and exports show a check run milestone."""

    code: str
    label: str
    floor_value: str
    discount: str
    model_id_text: str
    priority_text: str
    status_label: str


def to_check_run_milestone_view(item: CheckRunMilestone) -> CheckRunMilestoneView:
    return CheckRunMilestoneView(
        code=item.code,
        label=item.label,
        floor_value=format(item.floor_value, ".2f"),
        discount=format(item.discount, ".2f"),
        model_id_text=item.model_id,
        priority_text=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_check_run_milestone_views(items: list[CheckRunMilestone]) -> list[CheckRunMilestoneView]:
    views: list[CheckRunMilestoneView] = []
    for item in items:
        views.append(to_check_run_milestone_view(item))
    return views


def sum_check_run_milestone_view(view: CheckRunMilestoneView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_discount = float(view.discount)
    parsed_priority = int(view.priority_text)
    return parsed_floor_value + parsed_discount + float(parsed_priority)


def check_run_milestone_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def check_run_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def summarize_expectation_variances_for_milestone(items: list[ExpectationVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_check_run_milestones_from_variance(items: list[ExpectationVariance]) -> list[CheckRunMilestone]:
    out: list[CheckRunMilestone] = []
    for item in items:
        derived = new_check_run_milestone(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def resolve_check_run_milestone(item: CheckRunMilestone) -> str:
    return weighted_expectation_agreement_bucket(item.effective_volume())
