"""Parameter requests: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ParameterRequestStatus(StrEnum):
    """Where a parameter request is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ParameterRequest:
    """A parameter request. Its code is unique within a tenant."""

    code: str
    name: str
    expires_at: int
    notes: str
    null_ratio: float
    column: str
    status: ParameterRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterRequestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ParameterRequestStatus) -> bool:
        match self.status:
            case ParameterRequestStatus.DRAFT:
                match next_:
                    case ParameterRequestStatus.SUSPENDED:
                        return True
                return False
            case ParameterRequestStatus.PENDING:
                match next_:
                    case ParameterRequestStatus.ACTIVE:
                        return True
                return False
            case ParameterRequestStatus.ACTIVE:
                match next_:
                    case ParameterRequestStatus.SUSPENDED | ParameterRequestStatus.CLOSED:
                        return True
                return False
            case ParameterRequestStatus.SUSPENDED:
                match next_:
                    case ParameterRequestStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ParameterRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_total(self) -> float:
        return round(self.null_ratio * float(self.expires_at), 2)

    def copy(self) -> ParameterRequest:
        return ParameterRequest(
            code=self.code,
            name=self.name,
            expires_at=self.expires_at,
            notes=self.notes,
            null_ratio=self.null_ratio,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_parameter_request(code: str, name: str) -> ParameterRequest:
    """Starts a parameter request in status draft."""
    return ParameterRequest(
        code=code,
        name=name,
        expires_at=0,
        notes="",
        null_ratio=0.0,
        column="",
        status=ParameterRequestStatus.DRAFT,
    )


class ParameterRequestRule(Protocol):
    """A rule a parameter request must pass. Check returns its problems, or none."""

    def check(self, item: ParameterRequest) -> list[str]: ...


@dataclass
class ParameterRequestRequiredNameRule:
    message: str

    def check(self, item: ParameterRequest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterRequestNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: ParameterRequest) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ParameterRequestExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: ParameterRequest) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ParameterRequestValidator:
    """Runs every rule of a parameter request."""

    rules: list[ParameterRequestRule]

    def validate(self, item: ParameterRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ParameterRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ParameterRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_parameter_request_validator() -> ParameterRequestValidator:
    return ParameterRequestValidator(
        rules=[ParameterRequestRequiredNameRule(message="parameter request needs an entry"), ParameterRequestNullRatioRangeRule(min=2.5, max=416.2), ParameterRequestExpiresAtRangeRule(min=120, max=255)],
    )


class ParameterRequestAdjuster(Protocol):
    """One step of the parameter request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ParameterRequest, value: float) -> float: ...


@dataclass
class MinimumParameterRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ParameterRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedParameterRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ParameterRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingParameterRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ParameterRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ParameterRequestEngine:
    """Runs the parameter request steps in order and keeps a trace of each."""

    steps: list[ParameterRequestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ParameterRequest) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ParameterRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_parameter_request_engine(flags: Registry) -> ParameterRequestEngine:
    return ParameterRequestEngine(
        steps=[MinimumParameterRequestAdjuster(minimum=23.8), FlaggedParameterRequestAdjuster(flags=flags, flag="parameter-request-weighted", percent=-8.6), RoundingParameterRequestAdjuster(step=5.0)],
        trace=[],
        floor=4.8,
        ceiling=84614.8,
    )


@dataclass
class ParameterRequestView:
    """How screens and exports show a parameter request."""

    code: str
    name: str
    expires_at: str
    notes_text: str
    null_ratio: str
    column_text: str
    status_label: str


def to_parameter_request_view(item: ParameterRequest) -> ParameterRequestView:
    return ParameterRequestView(
        code=truncate(item.code, 120),
        name=truncate(item.name, 64),
        expires_at=str(item.expires_at),
        notes_text=item.notes,
        null_ratio=format(item.null_ratio, ".2f"),
        column_text=truncate(item.column, 80),
        status_label=f"{item.status}".upper(),
    )


def to_parameter_request_views(items: list[ParameterRequest]) -> list[ParameterRequestView]:
    views: list[ParameterRequestView] = []
    for item in items:
        views.append(to_parameter_request_view(item))
    return views


def sum_parameter_request_view(view: ParameterRequestView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_null_ratio = float(view.null_ratio)
    return float(parsed_expires_at) + parsed_null_ratio


def classify_parameter_request(score: float) -> str:
    """Names the band a parameter request score falls in."""
    if score < 53.3:
        return "minimal"
    if score < 72.1:
        return "high"
    if score < 89.3:
        return "critical"
    return "elevated"


def parameter_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def merge_parameter_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_parameter_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("parameter-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
