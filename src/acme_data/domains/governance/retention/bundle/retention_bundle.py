"""Retention bundles: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class RetentionBundleStatus(StrEnum):
    """Where a retention bundle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RetentionBundle:
    """One retention bundle, with what the planners need to act on it."""

    code: str
    label: str
    approved: bool
    limit: int
    owner_id: str
    weight: float
    accuracy: float
    cost: float
    description: str
    model_id: str
    feature_name: str
    status: RetentionBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionBundleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RetentionBundleStatus) -> bool:
        match self.status:
            case RetentionBundleStatus.CREATED:
                return next_ == RetentionBundleStatus.VALIDATED or next_ == RetentionBundleStatus.RETIRED
            case RetentionBundleStatus.VALIDATED:
                return next_ == RetentionBundleStatus.RETIRED
            case RetentionBundleStatus.PUBLISHED:
                match next_:
                    case RetentionBundleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RetentionBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'retention bundle'} {self.code}"

    def net_volume(self) -> float:
        return round(self.accuracy + self.weight, 2)

    def copy(self) -> RetentionBundle:
        return RetentionBundle(
            code=self.code,
            label=self.label,
            approved=self.approved,
            limit=self.limit,
            owner_id=self.owner_id,
            weight=self.weight,
            accuracy=self.accuracy,
            cost=self.cost,
            description=self.description,
            model_id=self.model_id,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_retention_bundle(code: str, label: str) -> RetentionBundle:
    """Starts a retention bundle in status created."""
    return RetentionBundle(
        code=code,
        label=label,
        approved=False,
        limit=0,
        owner_id="",
        weight=0.0,
        accuracy=0.0,
        cost=0.0,
        description="",
        model_id="",
        feature_name="",
        status=RetentionBundleStatus.CREATED,
    )


class RetentionBundleRule(Protocol):
    """A rule a retention bundle must pass. Check returns its problems, or none."""

    def check(self, item: RetentionBundle) -> list[str]: ...


@dataclass
class RetentionBundleOwnerIdLengthRule:
    max_length: int

    def check(self, item: RetentionBundle) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionBundleCodePrefixRule:
    prefix: str

    def check(self, item: RetentionBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RetentionBundleRequiredCodeRule:
    message: str

    def check(self, item: RetentionBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionBundleDescriptionLengthRule:
    max_length: int

    def check(self, item: RetentionBundle) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionBundleValidator:
    """Runs every rule of a retention bundle."""

    rules: list[RetentionBundleRule]

    def validate(self, item: RetentionBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RetentionBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RetentionBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_retention_bundle_validator() -> RetentionBundleValidator:
    return RetentionBundleValidator(
        rules=[RetentionBundleOwnerIdLengthRule(max_length=80), RetentionBundleCodePrefixRule(prefix="OPS"), RetentionBundleRequiredCodeRule(message="retention bundle needs a value"), RetentionBundleDescriptionLengthRule(max_length=16)],
    )


class RetentionBundleAdjuster(Protocol):
    """One step of the retention bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RetentionBundle, value: float) -> float: ...


@dataclass
class RoundingRetentionBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RetentionBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentRetentionBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RetentionBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelRetentionBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RetentionBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapRetentionBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RetentionBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RetentionBundleEngine:
    """Runs the retention bundle steps in order and keeps a trace of each."""

    steps: list[RetentionBundleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RetentionBundle) -> float:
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

    def evaluate_all(self, items: list[RetentionBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_retention_bundle_engine() -> RetentionBundleEngine:
    return RetentionBundleEngine(
        steps=[RoundingRetentionBundleAdjuster(step=0.05), PercentRetentionBundleAdjuster(percent=-0.2), LabelRetentionBundleAdjuster(factors={"central": 0.8, "north": 0.71}), CapRetentionBundleAdjuster(cap=32029.0)],
        trace=[],
        floor=3.5,
        ceiling=65471.8,
    )


@dataclass
class RetentionBundleView:
    """How screens and exports show a retention bundle."""

    code: str
    label: str
    approved_text: str
    limit_text: str
    owner_id: str
    weight: str
    accuracy: str
    cost: str
    description: str
    model_id: str
    feature_name: str
    status_label: str


def to_retention_bundle_view(item: RetentionBundle) -> RetentionBundleView:
    return RetentionBundleView(
        code=item.code,
        label=item.label,
        approved_text=f"{item.approved}",
        limit_text=str(item.limit),
        owner_id=item.owner_id,
        weight=format(item.weight, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        cost=format(item.cost, ".2f"),
        description=item.description,
        model_id=item.model_id,
        feature_name=item.feature_name,
        status_label=f"{item.status}".upper(),
    )


def to_retention_bundle_views(items: list[RetentionBundle]) -> list[RetentionBundleView]:
    views: list[RetentionBundleView] = []
    for item in items:
        views.append(to_retention_bundle_view(item))
    return views


def sum_retention_bundle_view(view: RetentionBundleView) -> float:
    parsed_limit = int(view.limit_text)
    parsed_weight = float(view.weight)
    parsed_accuracy = float(view.accuracy)
    return float(parsed_limit) + parsed_weight + parsed_accuracy


def merge_retention_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def retention_bundle_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def retention_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.66
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
