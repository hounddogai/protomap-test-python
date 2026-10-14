"""Deployment preferences: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class DeploymentPreferenceStatus(StrEnum):
    """Where a deployment preference is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DeploymentPreference:
    """One deployment preference, with what the planners need to act on it."""

    code: str
    label: str
    reviewer: str
    retries: int
    budget: float
    currency: str
    summary: str
    name: str
    ratio: float
    status: DeploymentPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentPreferenceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DeploymentPreferenceStatus) -> bool:
        match self.status:
            case DeploymentPreferenceStatus.OPEN:
                match next_:
                    case DeploymentPreferenceStatus.REOPENED:
                        return True
                return False
            case DeploymentPreferenceStatus.IN_REVIEW:
                match next_:
                    case DeploymentPreferenceStatus.ARCHIVED:
                        return True
                return False
            case DeploymentPreferenceStatus.RESOLVED:
                return next_ == DeploymentPreferenceStatus.ARCHIVED
            case DeploymentPreferenceStatus.REOPENED:
                match next_:
                    case DeploymentPreferenceStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: DeploymentPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_volume(self) -> float:
        return round(float(self.retries) * self.budget, 2)

    def copy(self) -> DeploymentPreference:
        return DeploymentPreference(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            retries=self.retries,
            budget=self.budget,
            currency=self.currency,
            summary=self.summary,
            name=self.name,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_deployment_preference(code: str, label: str) -> DeploymentPreference:
    """Starts a deployment preference in status open."""
    return DeploymentPreference(
        code=code,
        label=label,
        reviewer="",
        retries=0,
        budget=0.0,
        currency="",
        summary="",
        name="",
        ratio=0.0,
        status=DeploymentPreferenceStatus.OPEN,
    )


class DeploymentPreferenceRule(Protocol):
    """A rule a deployment preference must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentPreference) -> list[str]: ...


@dataclass
class DeploymentPreferenceRatioRangeRule:
    min: float
    max: float

    def check(self, item: DeploymentPreference) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DeploymentPreferenceBudgetRangeRule:
    min: float
    max: float

    def check(self, item: DeploymentPreference) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class DeploymentPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: DeploymentPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentPreferenceRequiredLabelRule:
    message: str

    def check(self, item: DeploymentPreference) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentPreferenceCurrencyLengthRule:
    max_length: int

    def check(self, item: DeploymentPreference) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentPreferenceReviewerLengthRule:
    max_length: int

    def check(self, item: DeploymentPreference) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentPreferenceValidator:
    """Runs every rule of a deployment preference."""

    rules: list[DeploymentPreferenceRule]

    def validate(self, item: DeploymentPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeploymentPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_preference_validator() -> DeploymentPreferenceValidator:
    return DeploymentPreferenceValidator(
        rules=[DeploymentPreferenceRatioRangeRule(min=9.3, max=4110.4), DeploymentPreferenceBudgetRangeRule(min=3.6, max=833.7), DeploymentPreferenceCodeLengthRule(max_length=3600), DeploymentPreferenceRequiredLabelRule(message="deployment preference needs an entry"), DeploymentPreferenceCurrencyLengthRule(max_length=1000), DeploymentPreferenceReviewerLengthRule(max_length=1000)],
    )


class DeploymentPreferenceStep(Protocol):
    """One step of the deployment preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeploymentPreference, value: float) -> float: ...


@dataclass
class TieredDeploymentPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeploymentPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingDeploymentPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeploymentPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapDeploymentPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeploymentPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DeploymentPreferenceRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: DeploymentPreference, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class MinimumDeploymentPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DeploymentPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DeploymentPreferenceEngine:
    """Runs the deployment preference steps in order and keeps a trace of each."""

    steps: list[DeploymentPreferenceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DeploymentPreference) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[DeploymentPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_deployment_preference_engine() -> DeploymentPreferenceEngine:
    return DeploymentPreferenceEngine(
        steps=[TieredDeploymentPreferenceAdjuster(bounds=[1268.0, 3678.0, 5785.0, 6506.0], rates=[1.0, 1.01, 0.88, 0.9]), RoundingDeploymentPreferenceAdjuster(step=5.0), CapDeploymentPreferenceAdjuster(cap=22252.0), DeploymentPreferenceRatioOffsetAdjuster(weight=1.05), MinimumDeploymentPreferenceAdjuster(minimum=10.1)],
        trace=[],
        floor=1.9,
        ceiling=28278.9,
    )


@dataclass
class DeploymentPreferenceView:
    """How screens and exports show a deployment preference."""

    code: str
    label: str
    reviewer: str
    retries_text: str
    budget: str
    currency: str
    summary: str
    name: str
    ratio: str
    status_label: str


def to_deployment_preference_view(item: DeploymentPreference) -> DeploymentPreferenceView:
    return DeploymentPreferenceView(
        code=item.code,
        label=item.label,
        reviewer=truncate(item.reviewer, 120),
        retries_text=str(item.retries),
        budget=format(item.budget, ".2f"),
        currency=truncate(item.currency, 40),
        summary=item.summary,
        name=item.name,
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_deployment_preference_views(items: list[DeploymentPreference]) -> list[DeploymentPreferenceView]:
    views: list[DeploymentPreferenceView] = []
    for item in items:
        views.append(to_deployment_preference_view(item))
    return views


def sum_deployment_preference_view(view: DeploymentPreferenceView) -> float:
    parsed_retries = int(view.retries_text)
    parsed_budget = float(view.budget)
    parsed_ratio = float(view.ratio)
    return float(parsed_retries) + parsed_budget + parsed_ratio


def deployment_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 81081.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 81081.0:
            break
        spent += amount
        accepted += 1
    return accepted


def deployment_preference_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_deployment_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("deployment-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_deployment_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
