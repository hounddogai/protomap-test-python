"""Scheduled quarantine variances: the record, its calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduledQuarantineVarianceStatus(StrEnum):
    """Where a scheduled quarantine variance is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduledQuarantineVariance:
    """The record of a scheduled quarantine variance and its current status."""

    code: str
    name: str
    ceiling: float
    freshness_hours: int
    created_at: int
    country: str
    null_ratio: float
    grace_days: int
    status: ScheduledQuarantineVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledQuarantineVarianceStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduledQuarantineVarianceStatus) -> bool:
        match self.status:
            case ScheduledQuarantineVarianceStatus.PLANNED:
                match next_:
                    case ScheduledQuarantineVarianceStatus.IN_PROGRESS | ScheduledQuarantineVarianceStatus.CANCELLED:
                        return True
                return False
            case ScheduledQuarantineVarianceStatus.SCHEDULED:
                match next_:
                    case ScheduledQuarantineVarianceStatus.IN_PROGRESS | ScheduledQuarantineVarianceStatus.COMPLETED:
                        return True
                return False
            case ScheduledQuarantineVarianceStatus.IN_PROGRESS:
                match next_:
                    case ScheduledQuarantineVarianceStatus.CANCELLED:
                        return True
                return False
            case ScheduledQuarantineVarianceStatus.COMPLETED:
                match next_:
                    case ScheduledQuarantineVarianceStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledQuarantineVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled quarantine variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_exposure(self) -> float:
        return round(float(self.grace_days) + float(self.created_at), 2)

    def copy(self) -> ScheduledQuarantineVariance:
        return ScheduledQuarantineVariance(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            freshness_hours=self.freshness_hours,
            created_at=self.created_at,
            country=self.country,
            null_ratio=self.null_ratio,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_scheduled_quarantine_variance(code: str, name: str) -> ScheduledQuarantineVariance:
    """Starts a scheduled quarantine variance in status planned."""
    return ScheduledQuarantineVariance(
        code=code,
        name=name,
        ceiling=0.0,
        freshness_hours=0,
        created_at=0,
        country="",
        null_ratio=0.0,
        grace_days=0,
        status=ScheduledQuarantineVarianceStatus.PLANNED,
    )


class ScheduledQuarantineVarianceModifier(Protocol):
    """One step of the scheduled quarantine variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledQuarantineVariance, value: float) -> float: ...


@dataclass
class RoundingScheduledQuarantineVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledQuarantineVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapScheduledQuarantineVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledQuarantineVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CountryScheduledQuarantineVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: ScheduledQuarantineVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumScheduledQuarantineVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledQuarantineVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ScheduledQuarantineVarianceEngine:
    """Runs the scheduled quarantine variance steps in order and keeps a trace of each."""

    steps: list[ScheduledQuarantineVarianceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduledQuarantineVariance) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledQuarantineVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_scheduled_quarantine_variance_engine() -> ScheduledQuarantineVarianceEngine:
    return ScheduledQuarantineVarianceEngine(
        steps=[RoundingScheduledQuarantineVarianceAdjuster(step=0.1), CapScheduledQuarantineVarianceAdjuster(cap=29616.0), CountryScheduledQuarantineVarianceAdjuster(factors={"north": 1.31}), MinimumScheduledQuarantineVarianceAdjuster(minimum=35.6)],
        trace=[],
        floor=0.9,
        ceiling=59744.3,
    )


def probe_scheduled_quarantine_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-quarantine-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_scheduled_quarantine_variance(score: float) -> str:
    """Names the band a scheduled quarantine variance score falls in."""
    if score < 35.7:
        return "elevated"
    if score < 74.9:
        return "watch"
    return "critical"
