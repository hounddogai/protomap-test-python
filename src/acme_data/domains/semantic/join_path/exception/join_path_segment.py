"""Join path segments: the record, its calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class JoinPathSegmentStatus(StrEnum):
    """Where a join path segment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class JoinPathSegment:
    """One join path segment, with what the planners need to act on it."""

    code: str
    name: str
    window_days: int
    priority: int
    attributes: dict[str, str]
    weight: float
    row_count: int
    maximum: float
    status: JoinPathSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathSegmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: JoinPathSegmentStatus) -> bool:
        match self.status:
            case JoinPathSegmentStatus.DRAFT:
                match next_:
                    case JoinPathSegmentStatus.PENDING | JoinPathSegmentStatus.CLOSED:
                        return True
                return False
            case JoinPathSegmentStatus.PENDING:
                return next_ == JoinPathSegmentStatus.ACTIVE
            case JoinPathSegmentStatus.ACTIVE:
                match next_:
                    case JoinPathSegmentStatus.CLOSED:
                        return True
                return False
            case JoinPathSegmentStatus.SUSPENDED:
                return next_ == JoinPathSegmentStatus.CLOSED
        return False

    def move_to(self, next_: JoinPathSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_value(self) -> float:
        return round(self.maximum * self.weight, 2)

    def copy(self) -> JoinPathSegment:
        return JoinPathSegment(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            priority=self.priority,
            attributes=self.attributes,
            weight=self.weight,
            row_count=self.row_count,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_join_path_segment(code: str, name: str) -> JoinPathSegment:
    """Starts a join path segment in status draft."""
    return JoinPathSegment(
        code=code,
        name=name,
        window_days=0,
        priority=0,
        attributes={},
        weight=0.0,
        row_count=0,
        maximum=0.0,
        status=JoinPathSegmentStatus.DRAFT,
    )


class JoinPathSegmentFactor(Protocol):
    """One step of the join path segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: JoinPathSegment, value: float) -> float: ...


@dataclass
class RoundingJoinPathSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: JoinPathSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentJoinPathSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: JoinPathSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredJoinPathSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: JoinPathSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumJoinPathSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: JoinPathSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class JoinPathSegmentEngine:
    """Runs the join path segment steps in order and keeps a trace of each."""

    steps: list[JoinPathSegmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: JoinPathSegment) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[JoinPathSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_join_path_segment_engine() -> JoinPathSegmentEngine:
    return JoinPathSegmentEngine(
        steps=[RoundingJoinPathSegmentAdjuster(step=0.1), PercentJoinPathSegmentAdjuster(percent=9.3), TieredJoinPathSegmentAdjuster(bounds=[4411.0, 5573.0, 6293.0, 8224.0], rates=[0.97, 1.1, 1.13, 1.15]), MinimumJoinPathSegmentAdjuster(minimum=42.8)],
        trace=[],
        floor=4.2,
        ceiling=12450.4,
    )


def normalize_join_path_segment_code(code: str) -> str:
    """Puts a join path segment code in its canonical JPS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("JPS-"):
        return clean
    return f"JPS-{clean.replace(' ', '-')}"


def probe_join_path_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("join-path-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def join_path_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 73201.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 73201.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_join_path_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
