"""Regional experiment overrides: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RegionalExperimentOverrideStatus(StrEnum):
    """Where a regional experiment override is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RegionalExperimentOverride:
    """The record of a regional experiment override and its current status."""

    code: str
    label: str
    score: float
    retries: int
    owner_id: str
    feature_name: str
    external_ref: str
    channel: str
    capacity: int
    amount: float
    status: RegionalExperimentOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalExperimentOverrideStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RegionalExperimentOverrideStatus) -> bool:
        match self.status:
            case RegionalExperimentOverrideStatus.PROPOSED:
                match next_:
                    case RegionalExperimentOverrideStatus.REJECTED:
                        return True
                return False
            case RegionalExperimentOverrideStatus.APPROVED:
                return next_ == RegionalExperimentOverrideStatus.REJECTED or next_ == RegionalExperimentOverrideStatus.WITHDRAWN
            case RegionalExperimentOverrideStatus.REJECTED:
                match next_:
                    case RegionalExperimentOverrideStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalExperimentOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional experiment override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_volume(self) -> float:
        return round(self.amount + float(self.retries), 2)

    def copy(self) -> RegionalExperimentOverride:
        return RegionalExperimentOverride(
            code=self.code,
            label=self.label,
            score=self.score,
            retries=self.retries,
            owner_id=self.owner_id,
            feature_name=self.feature_name,
            external_ref=self.external_ref,
            channel=self.channel,
            capacity=self.capacity,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_regional_experiment_override(code: str, label: str) -> RegionalExperimentOverride:
    """Starts a regional experiment override in status proposed."""
    return RegionalExperimentOverride(
        code=code,
        label=label,
        score=0.0,
        retries=0,
        owner_id="",
        feature_name="",
        external_ref="",
        channel="",
        capacity=0,
        amount=0.0,
        status=RegionalExperimentOverrideStatus.PROPOSED,
    )


class RegionalExperimentOverrideRule(Protocol):
    """A rule a regional experiment override must pass. Check returns its problems, or none."""

    def check(self, item: RegionalExperimentOverride) -> list[str]: ...


@dataclass
class RegionalExperimentOverrideAmountRangeRule:
    min: float
    max: float

    def check(self, item: RegionalExperimentOverride) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalExperimentOverrideOwnerIdLengthRule:
    max_length: int

    def check(self, item: RegionalExperimentOverride) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalExperimentOverrideScoreRangeRule:
    min: float
    max: float

    def check(self, item: RegionalExperimentOverride) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalExperimentOverrideAllowedFeatureNameRule:
    allowed: list[str]

    def check(self, item: RegionalExperimentOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.feature_name) in self.allowed:
            return [f"feature name {item.feature_name} is expired"]
        return []


@dataclass
class RegionalExperimentOverrideCapacityRangeRule:
    min: int
    max: int

    def check(self, item: RegionalExperimentOverride) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class RegionalExperimentOverrideRequiredLabelRule:
    message: str

    def check(self, item: RegionalExperimentOverride) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalExperimentOverrideValidator:
    """Runs every rule of a regional experiment override."""

    rules: list[RegionalExperimentOverrideRule]

    def validate(self, item: RegionalExperimentOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalExperimentOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalExperimentOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_experiment_override_validator() -> RegionalExperimentOverrideValidator:
    return RegionalExperimentOverrideValidator(
        rules=[RegionalExperimentOverrideAmountRangeRule(min=3.8, max=1521.6), RegionalExperimentOverrideOwnerIdLengthRule(max_length=16), RegionalExperimentOverrideScoreRangeRule(min=8.2, max=2178.3), RegionalExperimentOverrideAllowedFeatureNameRule(allowed=[]), RegionalExperimentOverrideCapacityRangeRule(min=16, max=1000), RegionalExperimentOverrideRequiredLabelRule(message="regional experiment override needs a value")],
    )


@dataclass
class RegionalExperimentOverrideView:
    """How screens and exports show a regional experiment override."""

    code_text: str
    label: str
    score: str
    retries: str
    owner_id: str
    feature_name_text: str
    external_ref: str
    channel: str
    capacity: str
    amount: str
    status_label: str


def to_regional_experiment_override_view(item: RegionalExperimentOverride) -> RegionalExperimentOverrideView:
    return RegionalExperimentOverrideView(
        code_text=item.code,
        label=item.label,
        score=format(item.score, ".2f"),
        retries=str(item.retries),
        owner_id=truncate(item.owner_id, 64),
        feature_name_text=item.feature_name,
        external_ref=truncate(item.external_ref, 64),
        channel=item.channel,
        capacity=str(item.capacity),
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_experiment_override_views(
    items: list[RegionalExperimentOverride],
) -> list[RegionalExperimentOverrideView]:
    views: list[RegionalExperimentOverrideView] = []
    for item in items:
        views.append(to_regional_experiment_override_view(item))
    return views


def sum_regional_experiment_override_view(view: RegionalExperimentOverrideView) -> float:
    parsed_score = float(view.score)
    parsed_retries = int(view.retries)
    parsed_capacity = int(view.capacity)
    return parsed_score + float(parsed_retries) + float(parsed_capacity)


def classify_regional_experiment_override(score: float) -> str:
    """Names the band a regional experiment override score falls in."""
    if score < 71.0:
        return "high"
    if score < 84.6:
        return "medium"
    return "critical"


def probe_regional_experiment_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-experiment-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_experiment_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.26
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_regional_experiment_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
