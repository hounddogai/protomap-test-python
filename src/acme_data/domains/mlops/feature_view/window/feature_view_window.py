"""Feature view windows: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class FeatureViewWindowStatus(StrEnum):
    """Where a feature view window is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FeatureViewWindow:
    """The record of a feature view window and its current status."""

    code: str
    title: str
    owner_id: str
    region: str
    watermark: int
    active: bool
    job_id: str
    partition: str
    status: FeatureViewWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewWindowStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewWindowStatus) -> bool:
        match self.status:
            case FeatureViewWindowStatus.OPEN:
                return next_ == FeatureViewWindowStatus.REOPENED
            case FeatureViewWindowStatus.IN_REVIEW:
                match next_:
                    case FeatureViewWindowStatus.REOPENED | FeatureViewWindowStatus.ARCHIVED:
                        return True
                return False
            case FeatureViewWindowStatus.RESOLVED:
                match next_:
                    case FeatureViewWindowStatus.REOPENED:
                        return True
                return False
            case FeatureViewWindowStatus.REOPENED:
                match next_:
                    case FeatureViewWindowStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: FeatureViewWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return float(self.watermark)

    def copy(self) -> FeatureViewWindow:
        return FeatureViewWindow(
            code=self.code,
            title=self.title,
            owner_id=self.owner_id,
            region=self.region,
            watermark=self.watermark,
            active=self.active,
            job_id=self.job_id,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_feature_view_window(code: str, title: str) -> FeatureViewWindow:
    """Starts a feature view window in status open."""
    return FeatureViewWindow(
        code=code,
        title=title,
        owner_id="",
        region="",
        watermark=0,
        active=False,
        job_id="",
        partition="",
        status=FeatureViewWindowStatus.OPEN,
    )


class FeatureViewWindowRule(Protocol):
    """A rule a feature view window must pass. Check returns its problems, or none."""

    def check(self, item: FeatureViewWindow) -> list[str]: ...


@dataclass
class FeatureViewWindowRequiredOwnerIdRule:
    message: str

    def check(self, item: FeatureViewWindow) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewWindowActiveGuardRule:
    limit: int

    def check(self, item: FeatureViewWindow) -> list[str]:
        if item.active and item.watermark > self.limit:
            return [f"watermark {item.watermark} exceeds {self.limit} while active"]
        return []


@dataclass
class FeatureViewWindowRequiredRegionRule:
    message: str

    def check(self, item: FeatureViewWindow) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewWindowRequiredTitleRule:
    message: str

    def check(self, item: FeatureViewWindow) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewWindowCodeLengthRule:
    max_length: int

    def check(self, item: FeatureViewWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewWindowAllowedTitleRule:
    allowed: list[str]

    def check(self, item: FeatureViewWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is blocked"]
        return []


@dataclass
class FeatureViewWindowValidator:
    """Runs every rule of a feature view window."""

    rules: list[FeatureViewWindowRule]

    def validate(self, item: FeatureViewWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FeatureViewWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FeatureViewWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_feature_view_window_validator() -> FeatureViewWindowValidator:
    return FeatureViewWindowValidator(
        rules=[FeatureViewWindowRequiredOwnerIdRule(message="feature view window needs this field"), FeatureViewWindowActiveGuardRule(limit=80), FeatureViewWindowRequiredRegionRule(message="feature view window needs this field"), FeatureViewWindowRequiredTitleRule(message="feature view window needs this field"), FeatureViewWindowCodeLengthRule(max_length=32), FeatureViewWindowAllowedTitleRule(allowed=["seasonal", "global", "global"])],
    )


class FeatureViewWindowModifier(Protocol):
    """One step of the feature view window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FeatureViewWindow, value: float) -> float: ...


@dataclass
class RoundingFeatureViewWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FeatureViewWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionFeatureViewWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: FeatureViewWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredFeatureViewWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FeatureViewWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumFeatureViewWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FeatureViewWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FeatureViewWindowEngine:
    """Runs the feature view window steps in order and keeps a trace of each."""

    steps: list[FeatureViewWindowModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FeatureViewWindow) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FeatureViewWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_feature_view_window_engine() -> FeatureViewWindowEngine:
    return FeatureViewWindowEngine(
        steps=[RoundingFeatureViewWindowAdjuster(step=0.05), RegionFeatureViewWindowAdjuster(factors={"central": 1.16, "east": 0.94, "north": 1.13}), TieredFeatureViewWindowAdjuster(bounds=[4068.0, 8084.0], rates=[1.2, 0.84]), MinimumFeatureViewWindowAdjuster(minimum=1.6)],
        trace=[],
        floor=3.9,
        ceiling=25182.6,
    )


def merge_feature_view_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_feature_view_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("feature-view-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
