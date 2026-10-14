"""Regional topic exceptions: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class RegionalTopicExceptionStatus(StrEnum):
    """Where a regional topic exception is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalTopicException:
    """A regional topic exception as the topic team keeps it."""

    code: str
    label: str
    phone: str
    region: str
    external_ref: str
    tags: list[str]
    ends_at: int
    threshold: float
    batch_size: int
    retries: int
    status: RegionalTopicExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalTopicExceptionStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalTopicExceptionStatus) -> bool:
        match self.status:
            case RegionalTopicExceptionStatus.IDLE:
                return next_ == RegionalTopicExceptionStatus.DRAINING
            case RegionalTopicExceptionStatus.WARMING:
                return next_ == RegionalTopicExceptionStatus.READY
            case RegionalTopicExceptionStatus.READY:
                return next_ == RegionalTopicExceptionStatus.DRAINING
            case RegionalTopicExceptionStatus.DRAINING:
                match next_:
                    case RegionalTopicExceptionStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalTopicExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional topic exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_load(self) -> float:
        return round(float(self.ends_at) + float(self.batch_size), 2)

    def copy(self) -> RegionalTopicException:
        return RegionalTopicException(
            code=self.code,
            label=self.label,
            phone=self.phone,
            region=self.region,
            external_ref=self.external_ref,
            tags=self.tags,
            ends_at=self.ends_at,
            threshold=self.threshold,
            batch_size=self.batch_size,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_regional_topic_exception(code: str, label: str) -> RegionalTopicException:
    """Starts a regional topic exception in status idle."""
    return RegionalTopicException(
        code=code,
        label=label,
        phone="",
        region="",
        external_ref="",
        tags=[],
        ends_at=0,
        threshold=0.0,
        batch_size=0,
        retries=0,
        status=RegionalTopicExceptionStatus.IDLE,
    )


class RegionalTopicExceptionRule(Protocol):
    """A rule a regional topic exception must pass. Check returns its problems, or none."""

    def check(self, item: RegionalTopicException) -> list[str]: ...


@dataclass
class RegionalTopicExceptionLabelLengthRule:
    max_length: int

    def check(self, item: RegionalTopicException) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalTopicExceptionThresholdRangeRule:
    min: float
    max: float

    def check(self, item: RegionalTopicException) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class RegionalTopicExceptionTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: RegionalTopicException) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class RegionalTopicExceptionRegionLengthRule:
    max_length: int

    def check(self, item: RegionalTopicException) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalTopicExceptionValidator:
    """Runs every rule of a regional topic exception."""

    rules: list[RegionalTopicExceptionRule]

    def validate(self, item: RegionalTopicException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalTopicException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalTopicException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_topic_exception_validator() -> RegionalTopicExceptionValidator:
    return RegionalTopicExceptionValidator(
        rules=[RegionalTopicExceptionLabelLengthRule(max_length=80), RegionalTopicExceptionThresholdRangeRule(min=9.3, max=1740.0), RegionalTopicExceptionTagsLimitRule(max_count=1000, banned=["fallback"]), RegionalTopicExceptionRegionLengthRule(max_length=80)],
    )


class RegionalTopicExceptionAdjuster(Protocol):
    """One step of the regional topic exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalTopicException, value: float) -> float: ...


@dataclass
class RoundingRegionalTopicExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalTopicException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedRegionalTopicExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalTopicException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRegionalTopicExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalTopicException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapRegionalTopicExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalTopicException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionalTopicExceptionEngine:
    """Runs the regional topic exception steps in order and keeps a trace of each."""

    steps: list[RegionalTopicExceptionAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalTopicException) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[RegionalTopicException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_topic_exception_engine(flags: Registry) -> RegionalTopicExceptionEngine:
    return RegionalTopicExceptionEngine(
        steps=[RoundingRegionalTopicExceptionAdjuster(step=0.05), FlaggedRegionalTopicExceptionAdjuster(flags=flags, flag="regional-topic-exception-tiered", percent=7.5), MinimumRegionalTopicExceptionAdjuster(minimum=29.7), CapRegionalTopicExceptionAdjuster(cap=26930.0)],
        trace=[],
        floor=4.5,
        ceiling=60932.4,
    )


def regional_topic_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.38
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def regional_topic_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def regional_topic_exception_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
