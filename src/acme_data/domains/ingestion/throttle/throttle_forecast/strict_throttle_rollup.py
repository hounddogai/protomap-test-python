"""Strict throttle rollups: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class StrictThrottleRollupStatus(StrEnum):
    """Where a strict throttle rollup is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StrictThrottleRollup:
    """The record of a strict throttle rollup and its current status."""

    code: str
    title: str
    minimum: float
    updated_at: int
    priority: int
    score: float
    bytes_scanned: int
    limit: int
    region: str
    reviewer: str
    window_days: int
    status: StrictThrottleRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictThrottleRollupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StrictThrottleRollupStatus) -> bool:
        match self.status:
            case StrictThrottleRollupStatus.PLANNED:
                return next_ == StrictThrottleRollupStatus.IN_PROGRESS or next_ == StrictThrottleRollupStatus.COMPLETED
            case StrictThrottleRollupStatus.SCHEDULED:
                return next_ == StrictThrottleRollupStatus.IN_PROGRESS or next_ == StrictThrottleRollupStatus.CANCELLED
            case StrictThrottleRollupStatus.IN_PROGRESS:
                return next_ == StrictThrottleRollupStatus.COMPLETED or next_ == StrictThrottleRollupStatus.CANCELLED
            case StrictThrottleRollupStatus.COMPLETED:
                return next_ == StrictThrottleRollupStatus.CANCELLED
        return False

    def move_to(self, next_: StrictThrottleRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict throttle rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_exposure(self) -> float:
        return round(float(self.window_days) + self.score, 2)

    def copy(self) -> StrictThrottleRollup:
        return StrictThrottleRollup(
            code=self.code,
            title=self.title,
            minimum=self.minimum,
            updated_at=self.updated_at,
            priority=self.priority,
            score=self.score,
            bytes_scanned=self.bytes_scanned,
            limit=self.limit,
            region=self.region,
            reviewer=self.reviewer,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_strict_throttle_rollup(code: str, title: str) -> StrictThrottleRollup:
    """Starts a strict throttle rollup in status planned."""
    return StrictThrottleRollup(
        code=code,
        title=title,
        minimum=0.0,
        updated_at=0,
        priority=0,
        score=0.0,
        bytes_scanned=0,
        limit=0,
        region="",
        reviewer="",
        window_days=0,
        status=StrictThrottleRollupStatus.PLANNED,
    )


class StrictThrottleRollupRule(Protocol):
    """A rule a strict throttle rollup must pass. Check returns its problems, or none."""

    def check(self, item: StrictThrottleRollup) -> list[str]: ...


@dataclass
class StrictThrottleRollupPriorityRangeRule:
    min: int
    max: int

    def check(self, item: StrictThrottleRollup) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class StrictThrottleRollupRequiredCodeRule:
    message: str

    def check(self, item: StrictThrottleRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictThrottleRollupRegionLengthRule:
    max_length: int

    def check(self, item: StrictThrottleRollup) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictThrottleRollupMinimumRangeRule:
    min: float
    max: float

    def check(self, item: StrictThrottleRollup) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class StrictThrottleRollupScoreRangeRule:
    min: float
    max: float

    def check(self, item: StrictThrottleRollup) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictThrottleRollupValidator:
    """Runs every rule of a strict throttle rollup."""

    rules: list[StrictThrottleRollupRule]

    def validate(self, item: StrictThrottleRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictThrottleRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictThrottleRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_throttle_rollup_validator() -> StrictThrottleRollupValidator:
    return StrictThrottleRollupValidator(
        rules=[StrictThrottleRollupPriorityRangeRule(min=1000, max=1000), StrictThrottleRollupRequiredCodeRule(message="strict throttle rollup needs a value"), StrictThrottleRollupRegionLengthRule(max_length=120), StrictThrottleRollupMinimumRangeRule(min=2.2, max=557.3), StrictThrottleRollupScoreRangeRule(min=3.1, max=428.1)],
    )


@dataclass
class StrictThrottleRollupView:
    """How screens and exports show a strict throttle rollup."""

    code: str
    title: str
    minimum: str
    updated_at: str
    priority: str
    score: str
    bytes_scanned: str
    limit_text: str
    region: str
    reviewer: str
    window_days: str
    status_label: str


def to_strict_throttle_rollup_view(item: StrictThrottleRollup) -> StrictThrottleRollupView:
    return StrictThrottleRollupView(
        code=item.code,
        title=item.title,
        minimum=format(item.minimum, ".2f"),
        updated_at=str(item.updated_at),
        priority=str(item.priority),
        score=format(item.score, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        limit_text=str(item.limit),
        region=truncate(item.region, 120),
        reviewer=item.reviewer,
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_strict_throttle_rollup_views(items: list[StrictThrottleRollup]) -> list[StrictThrottleRollupView]:
    views: list[StrictThrottleRollupView] = []
    for item in items:
        views.append(to_strict_throttle_rollup_view(item))
    return views


def sum_strict_throttle_rollup_view(view: StrictThrottleRollupView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_updated_at = int(view.updated_at)
    parsed_priority = int(view.priority)
    return parsed_minimum + float(parsed_updated_at) + float(parsed_priority)


def classify_strict_throttle_rollup(score: float) -> str:
    """Names the band a strict throttle rollup score falls in."""
    if score < 6.8:
        return "high"
    if score < 64.1:
        return "medium"
    if score < 74.5:
        return "watch"
    if score < 89.5:
        return "critical"
    return "minimal"


def normalize_strict_throttle_rollup_code(code: str) -> str:
    """Puts a strict throttle rollup code in its canonical STR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("STR-"):
        return clean
    return f"STR-{clean.replace(' ', '-')}"


def strict_throttle_rollup_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
