"""Lenient throttle segments: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LenientThrottleSegmentStatus(StrEnum):
    """Where a lenient throttle segment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LenientThrottleSegment:
    """The record of a lenient throttle segment and its current status."""

    code: str
    title: str
    segment: str
    created_at: int
    retries: int
    priority: int
    freshness_hours: int
    owner_id: str
    status: LenientThrottleSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientThrottleSegmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LenientThrottleSegmentStatus) -> bool:
        match self.status:
            case LenientThrottleSegmentStatus.OPEN:
                match next_:
                    case LenientThrottleSegmentStatus.IN_REVIEW | LenientThrottleSegmentStatus.ARCHIVED:
                        return True
                return False
            case LenientThrottleSegmentStatus.IN_REVIEW:
                match next_:
                    case LenientThrottleSegmentStatus.RESOLVED | LenientThrottleSegmentStatus.ARCHIVED:
                        return True
                return False
            case LenientThrottleSegmentStatus.RESOLVED:
                match next_:
                    case LenientThrottleSegmentStatus.REOPENED | LenientThrottleSegmentStatus.ARCHIVED:
                        return True
                return False
            case LenientThrottleSegmentStatus.REOPENED:
                match next_:
                    case LenientThrottleSegmentStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientThrottleSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient throttle segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_load(self) -> float:
        return round(float(self.retries) + float(self.priority), 2)

    def copy(self) -> LenientThrottleSegment:
        return LenientThrottleSegment(
            code=self.code,
            title=self.title,
            segment=self.segment,
            created_at=self.created_at,
            retries=self.retries,
            priority=self.priority,
            freshness_hours=self.freshness_hours,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_lenient_throttle_segment(code: str, title: str) -> LenientThrottleSegment:
    """Starts a lenient throttle segment in status open."""
    return LenientThrottleSegment(
        code=code,
        title=title,
        segment="",
        created_at=0,
        retries=0,
        priority=0,
        freshness_hours=0,
        owner_id="",
        status=LenientThrottleSegmentStatus.OPEN,
    )


class LenientThrottleSegmentRule(Protocol):
    """A rule a lenient throttle segment must pass. Check returns its problems, or none."""

    def check(self, item: LenientThrottleSegment) -> list[str]: ...


@dataclass
class LenientThrottleSegmentRequiredCodeRule:
    message: str

    def check(self, item: LenientThrottleSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientThrottleSegmentAllowedSegmentRule:
    allowed: list[str]

    def check(self, item: LenientThrottleSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.segment) in self.allowed:
            return [f"segment {item.segment} is above maximum"]
        return []


@dataclass
class LenientThrottleSegmentRequiredSegmentRule:
    message: str

    def check(self, item: LenientThrottleSegment) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientThrottleSegmentSegmentLengthRule:
    max_length: int

    def check(self, item: LenientThrottleSegment) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientThrottleSegmentCodePrefixRule:
    prefix: str

    def check(self, item: LenientThrottleSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientThrottleSegmentValidator:
    """Runs every rule of a lenient throttle segment."""

    rules: list[LenientThrottleSegmentRule]

    def validate(self, item: LenientThrottleSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientThrottleSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientThrottleSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_throttle_segment_validator() -> LenientThrottleSegmentValidator:
    return LenientThrottleSegmentValidator(
        rules=[LenientThrottleSegmentRequiredCodeRule(message="lenient throttle segment needs a value"), LenientThrottleSegmentAllowedSegmentRule(allowed=[]), LenientThrottleSegmentRequiredSegmentRule(message="lenient throttle segment needs an entry"), LenientThrottleSegmentSegmentLengthRule(max_length=255), LenientThrottleSegmentCodePrefixRule(prefix="OPS")],
    )


class LenientThrottleSegmentAdjuster(Protocol):
    """One step of the lenient throttle segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientThrottleSegment, value: float) -> float: ...


@dataclass
class LenientThrottleSegmentRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: LenientThrottleSegment, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class SegmentLenientThrottleSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: LenientThrottleSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedLenientThrottleSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientThrottleSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingLenientThrottleSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientThrottleSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredLenientThrottleSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientThrottleSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapLenientThrottleSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientThrottleSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LenientThrottleSegmentEngine:
    """Runs the lenient throttle segment steps in order and keeps a trace of each."""

    steps: list[LenientThrottleSegmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientThrottleSegment) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientThrottleSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_throttle_segment_engine(flags: Registry) -> LenientThrottleSegmentEngine:
    return LenientThrottleSegmentEngine(
        steps=[LenientThrottleSegmentRetriesOffsetAdjuster(weight=1.86), SegmentLenientThrottleSegmentAdjuster(factors={"north": 1.02, "east": 0.75, "online": 1.06}), FlaggedLenientThrottleSegmentAdjuster(flags=flags, flag="lenient-throttle-segment-scheduled", percent=-5.7), RoundingLenientThrottleSegmentAdjuster(step=5.0), TieredLenientThrottleSegmentAdjuster(bounds=[203.0, 1460.0, 6781.0, 8348.0], rates=[0.93, 0.82, 0.97, 1.0]), CapLenientThrottleSegmentAdjuster(cap=31118.0)],
        trace=[],
        floor=0.4,
        ceiling=82496.1,
    )


def classify_lenient_throttle_segment(score: float) -> str:
    """Names the band a lenient throttle segment score falls in."""
    if score < 14.5:
        return "critical"
    if score < 22.7:
        return "low"
    if score < 53.2:
        return "high"
    if score < 73.6:
        return "elevated"
    return "ok"


def normalize_lenient_throttle_segment_code(code: str) -> str:
    """Puts a lenient throttle segment code in its canonical LTS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LTS-"):
        return clean
    return f"LTS-{clean.replace(' ', '-')}"


def probe_lenient_throttle_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-throttle-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
