"""Regional schema exceptions: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RegionalSchemaExceptionStatus(StrEnum):
    """Where a regional schema exception is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalSchemaException:
    """One regional schema exception, with what the planners need to act on it."""

    code: str
    label: str
    sequence: int
    region: str
    reviewer: str
    currency: str
    owner_id: str
    status: RegionalSchemaExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalSchemaExceptionStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalSchemaExceptionStatus) -> bool:
        match self.status:
            case RegionalSchemaExceptionStatus.IDLE:
                return next_ == RegionalSchemaExceptionStatus.WARMING or next_ == RegionalSchemaExceptionStatus.STOPPED
            case RegionalSchemaExceptionStatus.WARMING:
                return next_ == RegionalSchemaExceptionStatus.DRAINING
            case RegionalSchemaExceptionStatus.READY:
                match next_:
                    case RegionalSchemaExceptionStatus.STOPPED:
                        return True
                return False
            case RegionalSchemaExceptionStatus.DRAINING:
                return next_ == RegionalSchemaExceptionStatus.STOPPED
        return False

    def move_to(self, next_: RegionalSchemaExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional schema exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'regional schema exception'} {self.code}"

    def measured_value(self) -> float:
        return float(self.sequence)

    def copy(self) -> RegionalSchemaException:
        return RegionalSchemaException(
            code=self.code,
            label=self.label,
            sequence=self.sequence,
            region=self.region,
            reviewer=self.reviewer,
            currency=self.currency,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_regional_schema_exception(code: str, label: str) -> RegionalSchemaException:
    """Starts a regional schema exception in status idle."""
    return RegionalSchemaException(
        code=code,
        label=label,
        sequence=0,
        region="",
        reviewer="",
        currency="",
        owner_id="",
        status=RegionalSchemaExceptionStatus.IDLE,
    )


class RegionalSchemaExceptionRule(Protocol):
    """A rule a regional schema exception must pass. Check returns its problems, or none."""

    def check(self, item: RegionalSchemaException) -> list[str]: ...


@dataclass
class RegionalSchemaExceptionRegionLengthRule:
    max_length: int

    def check(self, item: RegionalSchemaException) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalSchemaExceptionCodeLengthRule:
    max_length: int

    def check(self, item: RegionalSchemaException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalSchemaExceptionRequiredRegionRule:
    message: str

    def check(self, item: RegionalSchemaException) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalSchemaExceptionReviewerLengthRule:
    max_length: int

    def check(self, item: RegionalSchemaException) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalSchemaExceptionValidator:
    """Runs every rule of a regional schema exception."""

    rules: list[RegionalSchemaExceptionRule]

    def validate(self, item: RegionalSchemaException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalSchemaException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalSchemaException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_schema_exception_validator() -> RegionalSchemaExceptionValidator:
    return RegionalSchemaExceptionValidator(
        rules=[RegionalSchemaExceptionRegionLengthRule(max_length=86400), RegionalSchemaExceptionCodeLengthRule(max_length=64), RegionalSchemaExceptionRequiredRegionRule(message="regional schema exception needs a value"), RegionalSchemaExceptionReviewerLengthRule(max_length=16)],
    )


class RegionalSchemaExceptionAdjuster(Protocol):
    """One step of the regional schema exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalSchemaException, value: float) -> float: ...


@dataclass
class FlaggedRegionalSchemaExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalSchemaException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionRegionalSchemaExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: RegionalSchemaException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RegionalSchemaExceptionSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: RegionalSchemaException, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class RoundingRegionalSchemaExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalSchemaException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumRegionalSchemaExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalSchemaException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionalSchemaExceptionEngine:
    """Runs the regional schema exception steps in order and keeps a trace of each."""

    steps: list[RegionalSchemaExceptionAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalSchemaException) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalSchemaException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_schema_exception_engine(flags: Registry) -> RegionalSchemaExceptionEngine:
    return RegionalSchemaExceptionEngine(
        steps=[FlaggedRegionalSchemaExceptionAdjuster(flags=flags, flag="regional-schema-exception-fallback", percent=2.4), RegionRegionalSchemaExceptionAdjuster(factors={"central": 0.71, "north": 1.29}), RegionalSchemaExceptionSequenceOffsetAdjuster(weight=0.84), RoundingRegionalSchemaExceptionAdjuster(step=0.5), MinimumRegionalSchemaExceptionAdjuster(minimum=23.0)],
        trace=[],
        floor=2.0,
        ceiling=17875.4,
    )


@dataclass
class RegionalSchemaExceptionView:
    """How screens and exports show a regional schema exception."""

    code_text: str
    label: str
    sequence_text: str
    region: str
    reviewer: str
    currency_text: str
    owner_id_text: str
    status_label: str


def to_regional_schema_exception_view(item: RegionalSchemaException) -> RegionalSchemaExceptionView:
    return RegionalSchemaExceptionView(
        code_text=item.code,
        label=item.label,
        sequence_text=str(item.sequence),
        region=item.region,
        reviewer=item.reviewer,
        currency_text=item.currency,
        owner_id_text=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_regional_schema_exception_views(items: list[RegionalSchemaException]) -> list[RegionalSchemaExceptionView]:
    views: list[RegionalSchemaExceptionView] = []
    for item in items:
        views.append(to_regional_schema_exception_view(item))
    return views


def sum_regional_schema_exception_view(view: RegionalSchemaExceptionView) -> float:
    parsed_sequence = int(view.sequence_text)
    return float(parsed_sequence)


def regional_schema_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def probe_regional_schema_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-schema-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_regional_schema_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
