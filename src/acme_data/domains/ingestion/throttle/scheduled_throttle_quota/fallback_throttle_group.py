"""Fallback throttle groups: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class FallbackThrottleGroupStatus(StrEnum):
    """Where a fallback throttle group is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FallbackThrottleGroup:
    """A fallback throttle group as the throttle team keeps it."""

    code: str
    title: str
    visible: bool
    locale: str
    partition: str
    accuracy: float
    weight: float
    summary: str
    cost: float
    job_id: str
    status: FallbackThrottleGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackThrottleGroupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FallbackThrottleGroupStatus) -> bool:
        match self.status:
            case FallbackThrottleGroupStatus.PLANNED:
                return next_ == FallbackThrottleGroupStatus.SCHEDULED
            case FallbackThrottleGroupStatus.SCHEDULED:
                return next_ == FallbackThrottleGroupStatus.COMPLETED or next_ == FallbackThrottleGroupStatus.CANCELLED
            case FallbackThrottleGroupStatus.IN_PROGRESS:
                match next_:
                    case FallbackThrottleGroupStatus.COMPLETED:
                        return True
                return False
            case FallbackThrottleGroupStatus.COMPLETED:
                match next_:
                    case FallbackThrottleGroupStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackThrottleGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback throttle group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_volume(self) -> float:
        return round(self.cost * self.accuracy, 2)

    def copy(self) -> FallbackThrottleGroup:
        return FallbackThrottleGroup(
            code=self.code,
            title=self.title,
            visible=self.visible,
            locale=self.locale,
            partition=self.partition,
            accuracy=self.accuracy,
            weight=self.weight,
            summary=self.summary,
            cost=self.cost,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_fallback_throttle_group(code: str, title: str) -> FallbackThrottleGroup:
    """Starts a fallback throttle group in status planned."""
    return FallbackThrottleGroup(
        code=code,
        title=title,
        visible=False,
        locale="",
        partition="",
        accuracy=0.0,
        weight=0.0,
        summary="",
        cost=0.0,
        job_id="",
        status=FallbackThrottleGroupStatus.PLANNED,
    )


class FallbackThrottleGroupRule(Protocol):
    """A rule a fallback throttle group must pass. Check returns its problems, or none."""

    def check(self, item: FallbackThrottleGroup) -> list[str]: ...


@dataclass
class FallbackThrottleGroupWeightRangeRule:
    min: float
    max: float

    def check(self, item: FallbackThrottleGroup) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackThrottleGroupLocaleLengthRule:
    max_length: int

    def check(self, item: FallbackThrottleGroup) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackThrottleGroupRequiredPartitionRule:
    message: str

    def check(self, item: FallbackThrottleGroup) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackThrottleGroupVisibleGuardRule:
    limit: float

    def check(self, item: FallbackThrottleGroup) -> list[str]:
        if item.visible and item.accuracy > self.limit:
            return [f"accuracy {item.accuracy} exceeds {self.limit} while visible"]
        return []


@dataclass
class FallbackThrottleGroupValidator:
    """Runs every rule of a fallback throttle group."""

    rules: list[FallbackThrottleGroupRule]

    def validate(self, item: FallbackThrottleGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackThrottleGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackThrottleGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_throttle_group_validator() -> FallbackThrottleGroupValidator:
    return FallbackThrottleGroupValidator(
        rules=[FallbackThrottleGroupWeightRangeRule(min=5.3, max=831.8), FallbackThrottleGroupLocaleLengthRule(max_length=1000), FallbackThrottleGroupRequiredPartitionRule(message="fallback throttle group needs a value"), FallbackThrottleGroupVisibleGuardRule(limit=9.4)],
    )


class FallbackThrottleGroupStep(Protocol):
    """One step of the fallback throttle group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackThrottleGroup, value: float) -> float: ...


@dataclass
class TieredFallbackThrottleGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackThrottleGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentFallbackThrottleGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackThrottleGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedFallbackThrottleGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackThrottleGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackThrottleGroupEngine:
    """Runs the fallback throttle group steps in order and keeps a trace of each."""

    steps: list[FallbackThrottleGroupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FallbackThrottleGroup) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackThrottleGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_fallback_throttle_group_engine(flags: Registry) -> FallbackThrottleGroupEngine:
    return FallbackThrottleGroupEngine(
        steps=[TieredFallbackThrottleGroupAdjuster(bounds=[563.0, 2034.0, 3130.0], rates=[0.99, 1.05, 1.09]), PercentFallbackThrottleGroupAdjuster(percent=-23.7), FlaggedFallbackThrottleGroupAdjuster(flags=flags, flag="fallback-throttle-group-pending", percent=-3.1)],
        trace=[],
        floor=4.3,
        ceiling=53617.4,
    )


@dataclass
class FallbackThrottleGroupView:
    """How screens and exports show a fallback throttle group."""

    code_text: str
    title: str
    visible: str
    locale: str
    partition: str
    accuracy_text: str
    weight: str
    summary_text: str
    cost: str
    job_id: str
    status_label: str


def to_fallback_throttle_group_view(item: FallbackThrottleGroup) -> FallbackThrottleGroupView:
    return FallbackThrottleGroupView(
        code_text=item.code,
        title=truncate(item.title, 80),
        visible=f"{item.visible}",
        locale=item.locale,
        partition=truncate(item.partition, 64),
        accuracy_text=format(item.accuracy, ".2f"),
        weight=format(item.weight, ".2f"),
        summary_text=item.summary,
        cost=format(item.cost, ".2f"),
        job_id=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_throttle_group_views(items: list[FallbackThrottleGroup]) -> list[FallbackThrottleGroupView]:
    views: list[FallbackThrottleGroupView] = []
    for item in items:
        views.append(to_fallback_throttle_group_view(item))
    return views


def sum_fallback_throttle_group_view(view: FallbackThrottleGroupView) -> float:
    parsed_accuracy = float(view.accuracy_text)
    parsed_weight = float(view.weight)
    parsed_cost = float(view.cost)
    return parsed_accuracy + parsed_weight + parsed_cost


def probe_fallback_throttle_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-throttle-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def fallback_throttle_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def merge_fallback_throttle_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_throttle_group_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
