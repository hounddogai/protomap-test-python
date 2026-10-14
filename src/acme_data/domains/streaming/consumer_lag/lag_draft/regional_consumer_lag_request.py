"""Regional consumer lag requests: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RegionalConsumerLagRequestStatus(StrEnum):
    """Where a regional consumer lag request is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RegionalConsumerLagRequest:
    """One regional consumer lag request, with what the planners need to act on it."""

    code: str
    label: str
    pinned: bool
    duration_minutes: int
    model_id: str
    floor_value: float
    watermark: int
    status: RegionalConsumerLagRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalConsumerLagRequestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RegionalConsumerLagRequestStatus) -> bool:
        match self.status:
            case RegionalConsumerLagRequestStatus.OPEN:
                match next_:
                    case RegionalConsumerLagRequestStatus.ARCHIVED:
                        return True
                return False
            case RegionalConsumerLagRequestStatus.IN_REVIEW:
                return next_ == RegionalConsumerLagRequestStatus.REOPENED or next_ == RegionalConsumerLagRequestStatus.ARCHIVED
            case RegionalConsumerLagRequestStatus.RESOLVED:
                match next_:
                    case RegionalConsumerLagRequestStatus.REOPENED:
                        return True
                return False
            case RegionalConsumerLagRequestStatus.REOPENED:
                return next_ == RegionalConsumerLagRequestStatus.ARCHIVED
        return False

    def move_to(self, next_: RegionalConsumerLagRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional consumer lag request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_total(self) -> float:
        return round(float(self.duration_minutes) + float(self.watermark), 2)

    def copy(self) -> RegionalConsumerLagRequest:
        return RegionalConsumerLagRequest(
            code=self.code,
            label=self.label,
            pinned=self.pinned,
            duration_minutes=self.duration_minutes,
            model_id=self.model_id,
            floor_value=self.floor_value,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_consumer_lag_request(code: str, label: str) -> RegionalConsumerLagRequest:
    """Starts a regional consumer lag request in status open."""
    return RegionalConsumerLagRequest(
        code=code,
        label=label,
        pinned=False,
        duration_minutes=0,
        model_id="",
        floor_value=0.0,
        watermark=0,
        status=RegionalConsumerLagRequestStatus.OPEN,
    )


class RegionalConsumerLagRequestRule(Protocol):
    """A rule a regional consumer lag request must pass. Check returns its problems, or none."""

    def check(self, item: RegionalConsumerLagRequest) -> list[str]: ...


@dataclass
class RegionalConsumerLagRequestCodePrefixRule:
    prefix: str

    def check(self, item: RegionalConsumerLagRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalConsumerLagRequestRequiredModelIdRule:
    message: str

    def check(self, item: RegionalConsumerLagRequest) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalConsumerLagRequestWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: RegionalConsumerLagRequest) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class RegionalConsumerLagRequestValidator:
    """Runs every rule of a regional consumer lag request."""

    rules: list[RegionalConsumerLagRequestRule]

    def validate(self, item: RegionalConsumerLagRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalConsumerLagRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalConsumerLagRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_consumer_lag_request_validator() -> RegionalConsumerLagRequestValidator:
    return RegionalConsumerLagRequestValidator(
        rules=[RegionalConsumerLagRequestCodePrefixRule(prefix="ACM"), RegionalConsumerLagRequestRequiredModelIdRule(message="regional consumer lag request needs this field"), RegionalConsumerLagRequestWatermarkRangeRule(min=255, max=86400)],
    )


class RegionalConsumerLagRequestModifier(Protocol):
    """One step of the regional consumer lag request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalConsumerLagRequest, value: float) -> float: ...


@dataclass
class PercentRegionalConsumerLagRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalConsumerLagRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRegionalConsumerLagRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalConsumerLagRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingRegionalConsumerLagRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalConsumerLagRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionalConsumerLagRequestEngine:
    """Runs the regional consumer lag request steps in order and keeps a trace of each."""

    steps: list[RegionalConsumerLagRequestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalConsumerLagRequest) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalConsumerLagRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_consumer_lag_request_engine() -> RegionalConsumerLagRequestEngine:
    return RegionalConsumerLagRequestEngine(
        steps=[PercentRegionalConsumerLagRequestAdjuster(percent=17.8), CapRegionalConsumerLagRequestAdjuster(cap=43029.0), RoundingRegionalConsumerLagRequestAdjuster(step=5.0)],
        trace=[],
        floor=1.0,
        ceiling=62725.3,
    )


def regional_consumer_lag_request_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_regional_consumer_lag_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-consumer-lag-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_consumer_lag_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def classify_regional_consumer_lag_request(score: float) -> str:
    """Names the band a regional consumer lag request score falls in."""
    if score < 7.9:
        return "high"
    if score < 74.6:
        return "ok"
    return "low"
