"""Steward adjustments: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class StewardAdjustmentStatus(StrEnum):
    """Where a steward adjustment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class StewardAdjustment:
    """A steward adjustment. Its code is unique within a tenant."""

    code: str
    title: str
    created_at: int
    ceiling: float
    channel: str
    segment: str
    status: StewardAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardAdjustmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: StewardAdjustmentStatus) -> bool:
        match self.status:
            case StewardAdjustmentStatus.PROPOSED:
                match next_:
                    case StewardAdjustmentStatus.APPROVED:
                        return True
                return False
            case StewardAdjustmentStatus.APPROVED:
                return next_ == StewardAdjustmentStatus.REJECTED or next_ == StewardAdjustmentStatus.WITHDRAWN
            case StewardAdjustmentStatus.REJECTED:
                return next_ == StewardAdjustmentStatus.WITHDRAWN
        return False

    def move_to(self, next_: StewardAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_exposure(self) -> float:
        return round(self.ceiling + float(self.created_at), 2)

    def copy(self) -> StewardAdjustment:
        return StewardAdjustment(
            code=self.code,
            title=self.title,
            created_at=self.created_at,
            ceiling=self.ceiling,
            channel=self.channel,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_steward_adjustment(code: str, title: str) -> StewardAdjustment:
    """Starts a steward adjustment in status proposed."""
    return StewardAdjustment(
        code=code,
        title=title,
        created_at=0,
        ceiling=0.0,
        channel="",
        segment="",
        status=StewardAdjustmentStatus.PROPOSED,
    )


class StewardAdjustmentRule(Protocol):
    """A rule a steward adjustment must pass. Check returns its problems, or none."""

    def check(self, item: StewardAdjustment) -> list[str]: ...


@dataclass
class StewardAdjustmentRequiredTitleRule:
    message: str

    def check(self, item: StewardAdjustment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardAdjustmentCeilingRangeRule:
    min: float
    max: float

    def check(self, item: StewardAdjustment) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StewardAdjustmentTitleLengthRule:
    max_length: int

    def check(self, item: StewardAdjustment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardAdjustmentValidator:
    """Runs every rule of a steward adjustment."""

    rules: list[StewardAdjustmentRule]

    def validate(self, item: StewardAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StewardAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_adjustment_validator() -> StewardAdjustmentValidator:
    return StewardAdjustmentValidator(
        rules=[StewardAdjustmentRequiredTitleRule(message="steward adjustment needs this field"), StewardAdjustmentCeilingRangeRule(min=1.3, max=2072.3), StewardAdjustmentTitleLengthRule(max_length=16)],
    )


class StewardAdjustmentStep(Protocol):
    """One step of the steward adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StewardAdjustment, value: float) -> float: ...


@dataclass
class ChannelStewardAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: StewardAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingStewardAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StewardAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedStewardAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StewardAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StewardAdjustmentEngine:
    """Runs the steward adjustment steps in order and keeps a trace of each."""

    steps: list[StewardAdjustmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StewardAdjustment) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StewardAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_steward_adjustment_engine(flags: Registry) -> StewardAdjustmentEngine:
    return StewardAdjustmentEngine(
        steps=[ChannelStewardAdjustmentAdjuster(factors={"south": 0.8}), RoundingStewardAdjustmentAdjuster(step=0.05), FlaggedStewardAdjustmentAdjuster(flags=flags, flag="steward-adjustment-default", percent=0.1)],
        trace=[],
        floor=1.0,
        ceiling=74506.9,
    )


@dataclass
class StewardAdjustmentView:
    """How screens and exports show a steward adjustment."""

    code: str
    title: str
    created_at: str
    ceiling_text: str
    channel: str
    segment_text: str
    status_label: str


def to_steward_adjustment_view(item: StewardAdjustment) -> StewardAdjustmentView:
    return StewardAdjustmentView(
        code=item.code,
        title=item.title,
        created_at=str(item.created_at),
        ceiling_text=format(item.ceiling, ".2f"),
        channel=item.channel,
        segment_text=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_steward_adjustment_views(items: list[StewardAdjustment]) -> list[StewardAdjustmentView]:
    views: list[StewardAdjustmentView] = []
    for item in items:
        views.append(to_steward_adjustment_view(item))
    return views


def sum_steward_adjustment_view(view: StewardAdjustmentView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_ceiling = float(view.ceiling_text)
    return float(parsed_created_at) + parsed_ceiling


def steward_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 30305.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 30305.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_steward_adjustment(score: float) -> str:
    """Names the band a steward adjustment score falls in."""
    if score < 87.6:
        return "minimal"
    if score < 93.2:
        return "ok"
    if score < 98.3:
        return "medium"
    return "high"
