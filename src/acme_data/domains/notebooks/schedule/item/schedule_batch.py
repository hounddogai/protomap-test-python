"""Schedule batches: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ScheduleBatchStatus(StrEnum):
    """Where a schedule batch is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ScheduleBatch:
    """A schedule batch. Its code is unique within a tenant."""

    code: str
    title: str
    duration_minutes: int
    segment: str
    reviewer: str
    drift: float
    margin: float
    floor_value: float
    partition: str
    ends_at: int
    status: ScheduleBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleBatchStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ScheduleBatchStatus) -> bool:
        match self.status:
            case ScheduleBatchStatus.IDLE:
                match next_:
                    case ScheduleBatchStatus.WARMING | ScheduleBatchStatus.STOPPED:
                        return True
                return False
            case ScheduleBatchStatus.WARMING:
                return next_ == ScheduleBatchStatus.READY
            case ScheduleBatchStatus.READY:
                return next_ == ScheduleBatchStatus.STOPPED
            case ScheduleBatchStatus.DRAINING:
                match next_:
                    case ScheduleBatchStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduleBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_load(self) -> float:
        return round(float(self.duration_minutes) - self.margin, 2)

    def copy(self) -> ScheduleBatch:
        return ScheduleBatch(
            code=self.code,
            title=self.title,
            duration_minutes=self.duration_minutes,
            segment=self.segment,
            reviewer=self.reviewer,
            drift=self.drift,
            margin=self.margin,
            floor_value=self.floor_value,
            partition=self.partition,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_schedule_batch(code: str, title: str) -> ScheduleBatch:
    """Starts a schedule batch in status idle."""
    return ScheduleBatch(
        code=code,
        title=title,
        duration_minutes=0,
        segment="",
        reviewer="",
        drift=0.0,
        margin=0.0,
        floor_value=0.0,
        partition="",
        ends_at=0,
        status=ScheduleBatchStatus.IDLE,
    )


class ScheduleBatchRule(Protocol):
    """A rule a schedule batch must pass. Check returns its problems, or none."""

    def check(self, item: ScheduleBatch) -> list[str]: ...


@dataclass
class ScheduleBatchTitleLengthRule:
    max_length: int

    def check(self, item: ScheduleBatch) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleBatchAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ScheduleBatch) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is too long"]
        return []


@dataclass
class ScheduleBatchReviewerLengthRule:
    max_length: int

    def check(self, item: ScheduleBatch) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleBatchDriftRangeRule:
    min: float
    max: float

    def check(self, item: ScheduleBatch) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduleBatchValidator:
    """Runs every rule of a schedule batch."""

    rules: list[ScheduleBatchRule]

    def validate(self, item: ScheduleBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduleBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduleBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_batch_validator() -> ScheduleBatchValidator:
    return ScheduleBatchValidator(
        rules=[ScheduleBatchTitleLengthRule(max_length=1000), ScheduleBatchAllowedTitleRule(allowed=[]), ScheduleBatchReviewerLengthRule(max_length=120), ScheduleBatchDriftRangeRule(min=3.7, max=4505.0)],
    )


class ScheduleBatchModifier(Protocol):
    """One step of the schedule batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduleBatch, value: float) -> float: ...


@dataclass
class ScheduleBatchDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: ScheduleBatch, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class PercentScheduleBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduleBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedScheduleBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduleBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SegmentScheduleBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: ScheduleBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapScheduleBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduleBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingScheduleBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduleBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ScheduleBatchEngine:
    """Runs the schedule batch steps in order and keeps a trace of each."""

    steps: list[ScheduleBatchModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduleBatch) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduleBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_schedule_batch_engine(flags: Registry) -> ScheduleBatchEngine:
    return ScheduleBatchEngine(
        steps=[ScheduleBatchDurationMinutesOffsetAdjuster(weight=1.14), PercentScheduleBatchAdjuster(percent=-8.0), FlaggedScheduleBatchAdjuster(flags=flags, flag="schedule-batch-primary", percent=5.4), SegmentScheduleBatchAdjuster(factors={"retail": 0.73, "central": 1.33}), CapScheduleBatchAdjuster(cap=35594.0), RoundingScheduleBatchAdjuster(step=0.05)],
        trace=[],
        floor=3.5,
        ceiling=97495.9,
    )


@dataclass
class ScheduleBatchView:
    """How screens and exports show a schedule batch."""

    code_text: str
    title: str
    duration_minutes: str
    segment: str
    reviewer: str
    drift: str
    margin: str
    floor_value: str
    partition: str
    ends_at_text: str
    status_label: str


def to_schedule_batch_view(item: ScheduleBatch) -> ScheduleBatchView:
    return ScheduleBatchView(
        code_text=truncate(item.code, 120),
        title=item.title,
        duration_minutes=str(item.duration_minutes),
        segment=item.segment,
        reviewer=item.reviewer,
        drift=format(item.drift, ".2f"),
        margin=format(item.margin, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        partition=truncate(item.partition, 40),
        ends_at_text=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_schedule_batch_views(items: list[ScheduleBatch]) -> list[ScheduleBatchView]:
    views: list[ScheduleBatchView] = []
    for item in items:
        views.append(to_schedule_batch_view(item))
    return views


def sum_schedule_batch_view(view: ScheduleBatchView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_drift = float(view.drift)
    parsed_margin = float(view.margin)
    return float(parsed_duration_minutes) + parsed_drift + parsed_margin


def classify_schedule_batch(score: float) -> str:
    """Names the band a schedule batch score falls in."""
    if score < 5.3:
        return "ok"
    if score < 58.3:
        return "low"
    if score < 58.6:
        return "watch"
    if score < 67.1:
        return "high"
    return "elevated"


def schedule_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 19210.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 19210.0:
            break
        spent += amount
        accepted += 1
    return accepted
