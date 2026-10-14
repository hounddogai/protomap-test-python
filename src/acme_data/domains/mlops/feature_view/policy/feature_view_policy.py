"""Feature view policies: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class FeatureViewPolicyStatus(StrEnum):
    """Where a feature view policy is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FeatureViewPolicy:
    """A feature view policy. Its code is unique within a tenant."""

    code: str
    label: str
    schema_version: int
    tags: list[str]
    partition: str
    timezone: str
    sequence: int
    batch_size: int
    status: FeatureViewPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewPolicyStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewPolicyStatus) -> bool:
        match self.status:
            case FeatureViewPolicyStatus.OPEN:
                match next_:
                    case FeatureViewPolicyStatus.IN_REVIEW | FeatureViewPolicyStatus.REOPENED:
                        return True
                return False
            case FeatureViewPolicyStatus.IN_REVIEW:
                return next_ == FeatureViewPolicyStatus.REOPENED
            case FeatureViewPolicyStatus.RESOLVED:
                match next_:
                    case FeatureViewPolicyStatus.REOPENED | FeatureViewPolicyStatus.ARCHIVED:
                        return True
                return False
            case FeatureViewPolicyStatus.REOPENED:
                return next_ == FeatureViewPolicyStatus.ARCHIVED
        return False

    def move_to(self, next_: FeatureViewPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'feature view policy'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_total(self) -> float:
        return round(float(self.sequence) + float(self.schema_version), 2)

    def copy(self) -> FeatureViewPolicy:
        return FeatureViewPolicy(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            tags=self.tags,
            partition=self.partition,
            timezone=self.timezone,
            sequence=self.sequence,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_feature_view_policy(code: str, label: str) -> FeatureViewPolicy:
    """Starts a feature view policy in status open."""
    return FeatureViewPolicy(
        code=code,
        label=label,
        schema_version=0,
        tags=[],
        partition="",
        timezone="",
        sequence=0,
        batch_size=0,
        status=FeatureViewPolicyStatus.OPEN,
    )


class FeatureViewPolicyRule(Protocol):
    """A rule a feature view policy must pass. Check returns its problems, or none."""

    def check(self, item: FeatureViewPolicy) -> list[str]: ...


@dataclass
class FeatureViewPolicyRequiredPartitionRule:
    message: str

    def check(self, item: FeatureViewPolicy) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewPolicyCodePrefixRule:
    prefix: str

    def check(self, item: FeatureViewPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FeatureViewPolicyTimezoneLengthRule:
    max_length: int

    def check(self, item: FeatureViewPolicy) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewPolicyRequiredTimezoneRule:
    message: str

    def check(self, item: FeatureViewPolicy) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewPolicySequenceRangeRule:
    min: int
    max: int

    def check(self, item: FeatureViewPolicy) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class FeatureViewPolicyPartitionLengthRule:
    max_length: int

    def check(self, item: FeatureViewPolicy) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewPolicyValidator:
    """Runs every rule of a feature view policy."""

    rules: list[FeatureViewPolicyRule]

    def validate(self, item: FeatureViewPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FeatureViewPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FeatureViewPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_feature_view_policy_validator() -> FeatureViewPolicyValidator:
    return FeatureViewPolicyValidator(
        rules=[FeatureViewPolicyRequiredPartitionRule(message="feature view policy needs an entry"), FeatureViewPolicyCodePrefixRule(prefix="REF"), FeatureViewPolicyTimezoneLengthRule(max_length=64), FeatureViewPolicyRequiredTimezoneRule(message="feature view policy needs a value"), FeatureViewPolicySequenceRangeRule(min=86400, max=86400), FeatureViewPolicyPartitionLengthRule(max_length=3600)],
    )


class FeatureViewPolicyModifier(Protocol):
    """One step of the feature view policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FeatureViewPolicy, value: float) -> float: ...


@dataclass
class FlaggedFeatureViewPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FeatureViewPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelFeatureViewPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: FeatureViewPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingFeatureViewPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FeatureViewPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumFeatureViewPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FeatureViewPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapFeatureViewPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FeatureViewPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentFeatureViewPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FeatureViewPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FeatureViewPolicyEngine:
    """Runs the feature view policy steps in order and keeps a trace of each."""

    steps: list[FeatureViewPolicyModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FeatureViewPolicy) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[FeatureViewPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_feature_view_policy_engine(flags: Registry) -> FeatureViewPolicyEngine:
    return FeatureViewPolicyEngine(
        steps=[FlaggedFeatureViewPolicyAdjuster(flags=flags, flag="feature-view-policy-pending", percent=4.7), LabelFeatureViewPolicyAdjuster(factors={"south": 1.33}), RoundingFeatureViewPolicyAdjuster(step=0.5), MinimumFeatureViewPolicyAdjuster(minimum=16.3), CapFeatureViewPolicyAdjuster(cap=7739.0), PercentFeatureViewPolicyAdjuster(percent=14.2)],
        trace=[],
        floor=3.9,
        ceiling=34186.7,
    )


def feature_view_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.87
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_feature_view_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
