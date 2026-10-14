"""Adaptive training run profiles: the record, its calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class AdaptiveTrainingRunProfileStatus(StrEnum):
    """Where a adaptive training run profile is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class AdaptiveTrainingRunProfile:
    """A adaptive training run profile. Its code is unique within a tenant."""

    code: str
    label: str
    revision: int
    accuracy: float
    starts_at: int
    status: AdaptiveTrainingRunProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveTrainingRunProfileStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveTrainingRunProfileStatus) -> bool:
        match self.status:
            case AdaptiveTrainingRunProfileStatus.NEW:
                return next_ == AdaptiveTrainingRunProfileStatus.DONE
            case AdaptiveTrainingRunProfileStatus.QUEUED:
                match next_:
                    case AdaptiveTrainingRunProfileStatus.RUNNING:
                        return True
                return False
            case AdaptiveTrainingRunProfileStatus.RUNNING:
                return next_ == AdaptiveTrainingRunProfileStatus.DONE or next_ == AdaptiveTrainingRunProfileStatus.FAILED
            case AdaptiveTrainingRunProfileStatus.DONE:
                return next_ == AdaptiveTrainingRunProfileStatus.FAILED
        return False

    def move_to(self, next_: AdaptiveTrainingRunProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive training run profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{'adaptive training run profile'} {self.code}"

    def net_value(self) -> float:
        return round(self.accuracy + float(self.starts_at), 2)

    def copy(self) -> AdaptiveTrainingRunProfile:
        return AdaptiveTrainingRunProfile(
            code=self.code,
            label=self.label,
            revision=self.revision,
            accuracy=self.accuracy,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_training_run_profile(code: str, label: str) -> AdaptiveTrainingRunProfile:
    """Starts a adaptive training run profile in status new."""
    return AdaptiveTrainingRunProfile(
        code=code,
        label=label,
        revision=0,
        accuracy=0.0,
        starts_at=0,
        status=AdaptiveTrainingRunProfileStatus.NEW,
    )


class AdaptiveTrainingRunProfileModifier(Protocol):
    """One step of the adaptive training run profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveTrainingRunProfile, value: float) -> float: ...


@dataclass
class MinimumAdaptiveTrainingRunProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveTrainingRunProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedAdaptiveTrainingRunProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveTrainingRunProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelAdaptiveTrainingRunProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: AdaptiveTrainingRunProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentAdaptiveTrainingRunProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveTrainingRunProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveTrainingRunProfileAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: AdaptiveTrainingRunProfile, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class AdaptiveTrainingRunProfileEngine:
    """Runs the adaptive training run profile steps in order and keeps a trace of each."""

    steps: list[AdaptiveTrainingRunProfileModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveTrainingRunProfile) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveTrainingRunProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_training_run_profile_engine(flags: Registry) -> AdaptiveTrainingRunProfileEngine:
    return AdaptiveTrainingRunProfileEngine(
        steps=[MinimumAdaptiveTrainingRunProfileAdjuster(minimum=13.2), FlaggedAdaptiveTrainingRunProfileAdjuster(flags=flags, flag="adaptive-training-run-profile-strict", percent=4.6), LabelAdaptiveTrainingRunProfileAdjuster(factors={"south": 0.76, "east": 1.19}), PercentAdaptiveTrainingRunProfileAdjuster(percent=13.1), AdaptiveTrainingRunProfileAccuracyOffsetAdjuster(weight=0.15)],
        trace=[],
        floor=2.7,
        ceiling=91411.4,
    )


@dataclass
class AdaptiveTrainingRunProfileView:
    """How screens and exports show a adaptive training run profile."""

    code: str
    label: str
    revision_text: str
    accuracy: str
    starts_at: str
    status_label: str


def to_adaptive_training_run_profile_view(item: AdaptiveTrainingRunProfile) -> AdaptiveTrainingRunProfileView:
    return AdaptiveTrainingRunProfileView(
        code=item.code,
        label=item.label,
        revision_text=str(item.revision),
        accuracy=format(item.accuracy, ".2f"),
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_training_run_profile_views(
    items: list[AdaptiveTrainingRunProfile],
) -> list[AdaptiveTrainingRunProfileView]:
    views: list[AdaptiveTrainingRunProfileView] = []
    for item in items:
        views.append(to_adaptive_training_run_profile_view(item))
    return views


def sum_adaptive_training_run_profile_view(view: AdaptiveTrainingRunProfileView) -> float:
    parsed_revision = int(view.revision_text)
    parsed_accuracy = float(view.accuracy)
    parsed_starts_at = int(view.starts_at)
    return float(parsed_revision) + parsed_accuracy + float(parsed_starts_at)


def merge_adaptive_training_run_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def adaptive_training_run_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def adaptive_training_run_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.6
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
