"""Pending dead letter overrides: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.text import normalize


class PendingDeadLetterOverrideStatus(StrEnum):
    """Where a pending dead letter override is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PendingDeadLetterOverride:
    """A pending dead letter override. Its code is unique within a tenant."""

    code: str
    title: str
    score: float
    summary: str
    job_id: str
    status: PendingDeadLetterOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingDeadLetterOverrideStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PendingDeadLetterOverrideStatus) -> bool:
        match self.status:
            case PendingDeadLetterOverrideStatus.PROPOSED:
                match next_:
                    case PendingDeadLetterOverrideStatus.APPROVED | PendingDeadLetterOverrideStatus.WITHDRAWN:
                        return True
                return False
            case PendingDeadLetterOverrideStatus.APPROVED:
                return next_ == PendingDeadLetterOverrideStatus.WITHDRAWN
            case PendingDeadLetterOverrideStatus.REJECTED:
                return next_ == PendingDeadLetterOverrideStatus.WITHDRAWN
        return False

    def move_to(self, next_: PendingDeadLetterOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending dead letter override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'pending dead letter override'} {self.code}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> PendingDeadLetterOverride:
        return PendingDeadLetterOverride(
            code=self.code,
            title=self.title,
            score=self.score,
            summary=self.summary,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_dead_letter_override(code: str, title: str) -> PendingDeadLetterOverride:
    """Starts a pending dead letter override in status proposed."""
    return PendingDeadLetterOverride(
        code=code,
        title=title,
        score=0.0,
        summary="",
        job_id="",
        status=PendingDeadLetterOverrideStatus.PROPOSED,
    )


class PendingDeadLetterOverrideRule(Protocol):
    """A rule a pending dead letter override must pass. Check returns its problems, or none."""

    def check(self, item: PendingDeadLetterOverride) -> list[str]: ...


@dataclass
class PendingDeadLetterOverrideRequiredTitleRule:
    message: str

    def check(self, item: PendingDeadLetterOverride) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingDeadLetterOverrideRequiredCodeRule:
    message: str

    def check(self, item: PendingDeadLetterOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingDeadLetterOverrideJobIdLengthRule:
    max_length: int

    def check(self, item: PendingDeadLetterOverride) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingDeadLetterOverrideSummaryLengthRule:
    max_length: int

    def check(self, item: PendingDeadLetterOverride) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingDeadLetterOverrideAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: PendingDeadLetterOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is not allowed"]
        return []


@dataclass
class PendingDeadLetterOverrideValidator:
    """Runs every rule of a pending dead letter override."""

    rules: list[PendingDeadLetterOverrideRule]

    def validate(self, item: PendingDeadLetterOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingDeadLetterOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingDeadLetterOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_dead_letter_override_validator() -> PendingDeadLetterOverrideValidator:
    return PendingDeadLetterOverrideValidator(
        rules=[PendingDeadLetterOverrideRequiredTitleRule(message="pending dead letter override needs a value"), PendingDeadLetterOverrideRequiredCodeRule(message="pending dead letter override needs this field"), PendingDeadLetterOverrideJobIdLengthRule(max_length=64), PendingDeadLetterOverrideSummaryLengthRule(max_length=16), PendingDeadLetterOverrideAllowedSummaryRule(allowed=[])],
    )


class PendingDeadLetterOverrideModifier(Protocol):
    """One step of the pending dead letter override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingDeadLetterOverride, value: float) -> float: ...


@dataclass
class PercentPendingDeadLetterOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingDeadLetterOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPendingDeadLetterOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingDeadLetterOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PendingDeadLetterOverrideScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: PendingDeadLetterOverride, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class TieredPendingDeadLetterOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingDeadLetterOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitlePendingDeadLetterOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: PendingDeadLetterOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapPendingDeadLetterOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingDeadLetterOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PendingDeadLetterOverrideEngine:
    """Runs the pending dead letter override steps in order and keeps a trace of each."""

    steps: list[PendingDeadLetterOverrideModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingDeadLetterOverride) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[PendingDeadLetterOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_dead_letter_override_engine() -> PendingDeadLetterOverrideEngine:
    return PendingDeadLetterOverrideEngine(
        steps=[PercentPendingDeadLetterOverrideAdjuster(percent=-10.9), MinimumPendingDeadLetterOverrideAdjuster(minimum=44.0), PendingDeadLetterOverrideScoreOffsetAdjuster(weight=0.47), TieredPendingDeadLetterOverrideAdjuster(bounds=[2972.0, 5353.0, 7848.0, 9671.0], rates=[1.16, 0.89, 0.87, 0.83]), TitlePendingDeadLetterOverrideAdjuster(factors={"retail": 1.06}), CapPendingDeadLetterOverrideAdjuster(cap=9897.0)],
        trace=[],
        floor=1.1,
        ceiling=43395.9,
    )


def classify_pending_dead_letter_override(score: float) -> str:
    """Names the band a pending dead letter override score falls in."""
    if score < 64.2:
        return "critical"
    if score < 66.5:
        return "medium"
    return "watch"


def pending_dead_letter_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600
