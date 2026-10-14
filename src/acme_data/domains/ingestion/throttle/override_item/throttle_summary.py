"""Throttle summaries: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ThrottleSummaryStatus(StrEnum):
    """Where a throttle summary is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ThrottleSummary:
    """A throttle summary. Its code is unique within a tenant."""

    code: str
    label: str
    attempts: int
    locale: str
    retries: int
    freshness_hours: int
    maximum: float
    amount: float
    summary: str
    status: ThrottleSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleSummaryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ThrottleSummaryStatus) -> bool:
        match self.status:
            case ThrottleSummaryStatus.CREATED:
                return next_ == ThrottleSummaryStatus.PUBLISHED
            case ThrottleSummaryStatus.VALIDATED:
                match next_:
                    case ThrottleSummaryStatus.PUBLISHED | ThrottleSummaryStatus.RETIRED:
                        return True
                return False
            case ThrottleSummaryStatus.PUBLISHED:
                match next_:
                    case ThrottleSummaryStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ThrottleSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_total(self) -> float:
        return round(float(self.attempts) - self.amount, 2)

    def copy(self) -> ThrottleSummary:
        return ThrottleSummary(
            code=self.code,
            label=self.label,
            attempts=self.attempts,
            locale=self.locale,
            retries=self.retries,
            freshness_hours=self.freshness_hours,
            maximum=self.maximum,
            amount=self.amount,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_throttle_summary(code: str, label: str) -> ThrottleSummary:
    """Starts a throttle summary in status created."""
    return ThrottleSummary(
        code=code,
        label=label,
        attempts=0,
        locale="",
        retries=0,
        freshness_hours=0,
        maximum=0.0,
        amount=0.0,
        summary="",
        status=ThrottleSummaryStatus.CREATED,
    )


class ThrottleSummaryRule(Protocol):
    """A rule a throttle summary must pass. Check returns its problems, or none."""

    def check(self, item: ThrottleSummary) -> list[str]: ...


@dataclass
class ThrottleSummaryLocaleLengthRule:
    max_length: int

    def check(self, item: ThrottleSummary) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleSummaryRequiredCodeRule:
    message: str

    def check(self, item: ThrottleSummary) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleSummaryRequiredLabelRule:
    message: str

    def check(self, item: ThrottleSummary) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleSummaryLabelLengthRule:
    max_length: int

    def check(self, item: ThrottleSummary) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleSummaryValidator:
    """Runs every rule of a throttle summary."""

    rules: list[ThrottleSummaryRule]

    def validate(self, item: ThrottleSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ThrottleSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottleSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_summary_validator() -> ThrottleSummaryValidator:
    return ThrottleSummaryValidator(
        rules=[ThrottleSummaryLocaleLengthRule(max_length=86400), ThrottleSummaryRequiredCodeRule(message="throttle summary needs an entry"), ThrottleSummaryRequiredLabelRule(message="throttle summary needs a value"), ThrottleSummaryLabelLengthRule(max_length=80)],
    )


class ThrottleSummaryAdjuster(Protocol):
    """One step of the throttle summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ThrottleSummary, value: float) -> float: ...


@dataclass
class PercentThrottleSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ThrottleSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingThrottleSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ThrottleSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapThrottleSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ThrottleSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumThrottleSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ThrottleSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ThrottleSummaryEngine:
    """Runs the throttle summary steps in order and keeps a trace of each."""

    steps: list[ThrottleSummaryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ThrottleSummary) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ThrottleSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_throttle_summary_engine() -> ThrottleSummaryEngine:
    return ThrottleSummaryEngine(
        steps=[PercentThrottleSummaryAdjuster(percent=-15.3), RoundingThrottleSummaryAdjuster(step=0.25), CapThrottleSummaryAdjuster(cap=31341.0), MinimumThrottleSummaryAdjuster(minimum=27.1)],
        trace=[],
        floor=0.4,
        ceiling=37759.7,
    )


def probe_throttle_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("throttle-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def throttle_summary_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def throttle_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def throttle_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.23
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
