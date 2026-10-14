"""Retention summaries: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class RetentionSummaryStatus(StrEnum):
    """Where a retention summary is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RetentionSummary:
    """One retention summary, with what the planners need to act on it."""

    code: str
    label: str
    summary: str
    revision: int
    country: str
    status: RetentionSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionSummaryStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RetentionSummaryStatus) -> bool:
        match self.status:
            case RetentionSummaryStatus.PROPOSED:
                return next_ == RetentionSummaryStatus.REJECTED
            case RetentionSummaryStatus.APPROVED:
                return next_ == RetentionSummaryStatus.REJECTED or next_ == RetentionSummaryStatus.WITHDRAWN
            case RetentionSummaryStatus.REJECTED:
                return next_ == RetentionSummaryStatus.WITHDRAWN
        return False

    def move_to(self, next_: RetentionSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'retention summary'} {self.code}"

    def measured_value(self) -> float:
        return float(self.revision)

    def copy(self) -> RetentionSummary:
        return RetentionSummary(
            code=self.code,
            label=self.label,
            summary=self.summary,
            revision=self.revision,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_retention_summary(code: str, label: str) -> RetentionSummary:
    """Starts a retention summary in status proposed."""
    return RetentionSummary(
        code=code,
        label=label,
        summary="",
        revision=0,
        country="",
        status=RetentionSummaryStatus.PROPOSED,
    )


class RetentionSummaryRule(Protocol):
    """A rule a retention summary must pass. Check returns its problems, or none."""

    def check(self, item: RetentionSummary) -> list[str]: ...


@dataclass
class RetentionSummaryLabelLengthRule:
    max_length: int

    def check(self, item: RetentionSummary) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionSummaryCodePrefixRule:
    prefix: str

    def check(self, item: RetentionSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RetentionSummaryRequiredSummaryRule:
    message: str

    def check(self, item: RetentionSummary) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionSummarySummaryLengthRule:
    max_length: int

    def check(self, item: RetentionSummary) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionSummaryValidator:
    """Runs every rule of a retention summary."""

    rules: list[RetentionSummaryRule]

    def validate(self, item: RetentionSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RetentionSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RetentionSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_retention_summary_validator() -> RetentionSummaryValidator:
    return RetentionSummaryValidator(
        rules=[RetentionSummaryLabelLengthRule(max_length=1000), RetentionSummaryCodePrefixRule(prefix="Q"), RetentionSummaryRequiredSummaryRule(message="retention summary needs a value"), RetentionSummarySummaryLengthRule(max_length=120)],
    )


class RetentionSummaryModifier(Protocol):
    """One step of the retention summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RetentionSummary, value: float) -> float: ...


@dataclass
class CountryRetentionSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: RetentionSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedRetentionSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RetentionSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRetentionSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RetentionSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RetentionSummaryEngine:
    """Runs the retention summary steps in order and keeps a trace of each."""

    steps: list[RetentionSummaryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RetentionSummary) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RetentionSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_retention_summary_engine(flags: Registry) -> RetentionSummaryEngine:
    return RetentionSummaryEngine(
        steps=[CountryRetentionSummaryAdjuster(factors={"south": 0.79}), FlaggedRetentionSummaryAdjuster(flags=flags, flag="retention-summary-manual", percent=9.6), MinimumRetentionSummaryAdjuster(minimum=35.8)],
        trace=[],
        floor=1.3,
        ceiling=6406.3,
    )


def retention_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def retention_summary_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_retention_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_retention_summary_code(code: str) -> str:
    """Puts a retention summary code in its canonical RS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RS-"):
        return clean
    return f"RS-{clean.replace(' ', '-')}"
