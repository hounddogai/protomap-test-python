"""Rolling consumer lag metrics: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RollingConsumerLagMetricStatus(StrEnum):
    """Where a rolling consumer lag metric is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingConsumerLagMetric:
    """A rolling consumer lag metric. Its code is unique within a tenant."""

    code: str
    label: str
    attempts: int
    phone: str
    pinned: bool
    weight: float
    feature_name: str
    external_ref: str
    name: str
    checksum: str
    description: str
    status: RollingConsumerLagMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingConsumerLagMetricStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingConsumerLagMetricStatus) -> bool:
        match self.status:
            case RollingConsumerLagMetricStatus.DRAFT:
                match next_:
                    case RollingConsumerLagMetricStatus.PENDING | RollingConsumerLagMetricStatus.CLOSED:
                        return True
                return False
            case RollingConsumerLagMetricStatus.PENDING:
                return next_ == RollingConsumerLagMetricStatus.ACTIVE or next_ == RollingConsumerLagMetricStatus.CLOSED
            case RollingConsumerLagMetricStatus.ACTIVE:
                return next_ == RollingConsumerLagMetricStatus.CLOSED
            case RollingConsumerLagMetricStatus.SUSPENDED:
                match next_:
                    case RollingConsumerLagMetricStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingConsumerLagMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling consumer lag metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_value(self) -> float:
        return round(float(self.attempts) - self.weight, 2)

    def copy(self) -> RollingConsumerLagMetric:
        return RollingConsumerLagMetric(
            code=self.code,
            label=self.label,
            attempts=self.attempts,
            phone=self.phone,
            pinned=self.pinned,
            weight=self.weight,
            feature_name=self.feature_name,
            external_ref=self.external_ref,
            name=self.name,
            checksum=self.checksum,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rolling_consumer_lag_metric(code: str, label: str) -> RollingConsumerLagMetric:
    """Starts a rolling consumer lag metric in status draft."""
    return RollingConsumerLagMetric(
        code=code,
        label=label,
        attempts=0,
        phone="",
        pinned=False,
        weight=0.0,
        feature_name="",
        external_ref="",
        name="",
        checksum="",
        description="",
        status=RollingConsumerLagMetricStatus.DRAFT,
    )


class RollingConsumerLagMetricRule(Protocol):
    """A rule a rolling consumer lag metric must pass. Check returns its problems, or none."""

    def check(self, item: RollingConsumerLagMetric) -> list[str]: ...


@dataclass
class RollingConsumerLagMetricRequiredLabelRule:
    message: str

    def check(self, item: RollingConsumerLagMetric) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingConsumerLagMetricRequiredPhoneRule:
    message: str

    def check(self, item: RollingConsumerLagMetric) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingConsumerLagMetricCodeLengthRule:
    max_length: int

    def check(self, item: RollingConsumerLagMetric) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingConsumerLagMetricValidator:
    """Runs every rule of a rolling consumer lag metric."""

    rules: list[RollingConsumerLagMetricRule]

    def validate(self, item: RollingConsumerLagMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingConsumerLagMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingConsumerLagMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_consumer_lag_metric_validator() -> RollingConsumerLagMetricValidator:
    return RollingConsumerLagMetricValidator(
        rules=[RollingConsumerLagMetricRequiredLabelRule(message="rolling consumer lag metric needs an entry"), RollingConsumerLagMetricRequiredPhoneRule(message="rolling consumer lag metric needs a value"), RollingConsumerLagMetricCodeLengthRule(max_length=86400)],
    )


class RollingConsumerLagMetricModifier(Protocol):
    """One step of the rolling consumer lag metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingConsumerLagMetric, value: float) -> float: ...


@dataclass
class MinimumRollingConsumerLagMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingConsumerLagMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentRollingConsumerLagMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingConsumerLagMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedRollingConsumerLagMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingConsumerLagMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRollingConsumerLagMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingConsumerLagMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RollingConsumerLagMetricAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: RollingConsumerLagMetric, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class RollingConsumerLagMetricEngine:
    """Runs the rolling consumer lag metric steps in order and keeps a trace of each."""

    steps: list[RollingConsumerLagMetricModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingConsumerLagMetric) -> float:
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

    def evaluate_all(self, items: list[RollingConsumerLagMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_consumer_lag_metric_engine(flags: Registry) -> RollingConsumerLagMetricEngine:
    return RollingConsumerLagMetricEngine(
        steps=[MinimumRollingConsumerLagMetricAdjuster(minimum=46.0), PercentRollingConsumerLagMetricAdjuster(percent=21.4), FlaggedRollingConsumerLagMetricAdjuster(flags=flags, flag="rolling-consumer-lag-metric-rolling", percent=-6.8), CapRollingConsumerLagMetricAdjuster(cap=24460.0), RollingConsumerLagMetricAttemptsOffsetAdjuster(weight=0.73)],
        trace=[],
        floor=2.2,
        ceiling=5743.8,
    )


def rolling_consumer_lag_metric_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_rolling_consumer_lag_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-consumer-lag-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def rolling_consumer_lag_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.53
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def rolling_consumer_lag_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
