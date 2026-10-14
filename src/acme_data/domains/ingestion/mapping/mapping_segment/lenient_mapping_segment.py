"""Lenient mapping segments: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class LenientMappingSegmentStatus(StrEnum):
    """Where a lenient mapping segment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LenientMappingSegment:
    """A lenient mapping segment. Its code is unique within a tenant."""

    code: str
    label: str
    column: str
    limit: int
    drift: float
    expires_at: int
    timezone: str
    approved: bool
    status: LenientMappingSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientMappingSegmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LenientMappingSegmentStatus) -> bool:
        match self.status:
            case LenientMappingSegmentStatus.NEW:
                return next_ == LenientMappingSegmentStatus.DONE or next_ == LenientMappingSegmentStatus.FAILED
            case LenientMappingSegmentStatus.QUEUED:
                return next_ == LenientMappingSegmentStatus.FAILED
            case LenientMappingSegmentStatus.RUNNING:
                return next_ == LenientMappingSegmentStatus.DONE or next_ == LenientMappingSegmentStatus.FAILED
            case LenientMappingSegmentStatus.DONE:
                return next_ == LenientMappingSegmentStatus.FAILED
        return False

    def move_to(self, next_: LenientMappingSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient mapping segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_exposure(self) -> float:
        return round(float(self.limit) - float(self.expires_at), 2)

    def copy(self) -> LenientMappingSegment:
        return LenientMappingSegment(
            code=self.code,
            label=self.label,
            column=self.column,
            limit=self.limit,
            drift=self.drift,
            expires_at=self.expires_at,
            timezone=self.timezone,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_mapping_segment(code: str, label: str) -> LenientMappingSegment:
    """Starts a lenient mapping segment in status new."""
    return LenientMappingSegment(
        code=code,
        label=label,
        column="",
        limit=0,
        drift=0.0,
        expires_at=0,
        timezone="",
        approved=False,
        status=LenientMappingSegmentStatus.NEW,
    )


class LenientMappingSegmentRule(Protocol):
    """A rule a lenient mapping segment must pass. Check returns its problems, or none."""

    def check(self, item: LenientMappingSegment) -> list[str]: ...


@dataclass
class LenientMappingSegmentRequiredCodeRule:
    message: str

    def check(self, item: LenientMappingSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientMappingSegmentRequiredLabelRule:
    message: str

    def check(self, item: LenientMappingSegment) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientMappingSegmentCodePrefixRule:
    prefix: str

    def check(self, item: LenientMappingSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientMappingSegmentValidator:
    """Runs every rule of a lenient mapping segment."""

    rules: list[LenientMappingSegmentRule]

    def validate(self, item: LenientMappingSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientMappingSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientMappingSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_mapping_segment_validator() -> LenientMappingSegmentValidator:
    return LenientMappingSegmentValidator(
        rules=[LenientMappingSegmentRequiredCodeRule(message="lenient mapping segment needs this field"), LenientMappingSegmentRequiredLabelRule(message="lenient mapping segment needs a value"), LenientMappingSegmentCodePrefixRule(prefix="REF")],
    )


class LenientMappingSegmentStep(Protocol):
    """One step of the lenient mapping segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientMappingSegment, value: float) -> float: ...


@dataclass
class CapLenientMappingSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientMappingSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingLenientMappingSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientMappingSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LenientMappingSegmentExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: LenientMappingSegment, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class PercentLenientMappingSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientMappingSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientMappingSegmentEngine:
    """Runs the lenient mapping segment steps in order and keeps a trace of each."""

    steps: list[LenientMappingSegmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LenientMappingSegment) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientMappingSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_lenient_mapping_segment_engine() -> LenientMappingSegmentEngine:
    return LenientMappingSegmentEngine(
        steps=[CapLenientMappingSegmentAdjuster(cap=30148.0), RoundingLenientMappingSegmentAdjuster(step=0.05), LenientMappingSegmentExpiresAtOffsetAdjuster(weight=1.43), PercentLenientMappingSegmentAdjuster(percent=2.0)],
        trace=[],
        floor=2.1,
        ceiling=48123.2,
    )


def merge_lenient_mapping_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_mapping_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 48773.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 48773.0:
            break
        spent += amount
        accepted += 1
    return accepted
