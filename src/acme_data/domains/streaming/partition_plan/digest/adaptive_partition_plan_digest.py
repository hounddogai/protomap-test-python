"""Adaptive partition plan digests: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class AdaptivePartitionPlanDigestStatus(StrEnum):
    """Where a adaptive partition plan digest is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AdaptivePartitionPlanDigest:
    """The record of a adaptive partition plan digest and its current status."""

    code: str
    label: str
    limit: int
    rate: float
    sample_rate: float
    visible: bool
    status: AdaptivePartitionPlanDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptivePartitionPlanDigestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptivePartitionPlanDigestStatus) -> bool:
        match self.status:
            case AdaptivePartitionPlanDigestStatus.REQUESTED:
                return next_ == AdaptivePartitionPlanDigestStatus.EXPIRED
            case AdaptivePartitionPlanDigestStatus.GRANTED:
                return next_ == AdaptivePartitionPlanDigestStatus.REVOKED or next_ == AdaptivePartitionPlanDigestStatus.EXPIRED
            case AdaptivePartitionPlanDigestStatus.REVOKED:
                return next_ == AdaptivePartitionPlanDigestStatus.EXPIRED
        return False

    def move_to(self, next_: AdaptivePartitionPlanDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive partition plan digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'adaptive partition plan digest'} {self.code}"

    def projected_value(self) -> float:
        return round(self.rate - self.sample_rate, 2)

    def copy(self) -> AdaptivePartitionPlanDigest:
        return AdaptivePartitionPlanDigest(
            code=self.code,
            label=self.label,
            limit=self.limit,
            rate=self.rate,
            sample_rate=self.sample_rate,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_partition_plan_digest(code: str, label: str) -> AdaptivePartitionPlanDigest:
    """Starts a adaptive partition plan digest in status requested."""
    return AdaptivePartitionPlanDigest(
        code=code,
        label=label,
        limit=0,
        rate=0.0,
        sample_rate=0.0,
        visible=False,
        status=AdaptivePartitionPlanDigestStatus.REQUESTED,
    )


class AdaptivePartitionPlanDigestRule(Protocol):
    """A rule a adaptive partition plan digest must pass. Check returns its problems, or none."""

    def check(self, item: AdaptivePartitionPlanDigest) -> list[str]: ...


@dataclass
class AdaptivePartitionPlanDigestRateRangeRule:
    min: float
    max: float

    def check(self, item: AdaptivePartitionPlanDigest) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptivePartitionPlanDigestCodePrefixRule:
    prefix: str

    def check(self, item: AdaptivePartitionPlanDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptivePartitionPlanDigestRequiredCodeRule:
    message: str

    def check(self, item: AdaptivePartitionPlanDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptivePartitionPlanDigestValidator:
    """Runs every rule of a adaptive partition plan digest."""

    rules: list[AdaptivePartitionPlanDigestRule]

    def validate(self, item: AdaptivePartitionPlanDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptivePartitionPlanDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptivePartitionPlanDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_partition_plan_digest_validator() -> AdaptivePartitionPlanDigestValidator:
    return AdaptivePartitionPlanDigestValidator(
        rules=[AdaptivePartitionPlanDigestRateRangeRule(min=2.9, max=4661.1), AdaptivePartitionPlanDigestCodePrefixRule(prefix="REF"), AdaptivePartitionPlanDigestRequiredCodeRule(message="adaptive partition plan digest needs this field")],
    )


class AdaptivePartitionPlanDigestStep(Protocol):
    """One step of the adaptive partition plan digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptivePartitionPlanDigest, value: float) -> float: ...


@dataclass
class RoundingAdaptivePartitionPlanDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptivePartitionPlanDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapAdaptivePartitionPlanDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptivePartitionPlanDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedAdaptivePartitionPlanDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptivePartitionPlanDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptivePartitionPlanDigestRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: AdaptivePartitionPlanDigest, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class PercentAdaptivePartitionPlanDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptivePartitionPlanDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptivePartitionPlanDigestEngine:
    """Runs the adaptive partition plan digest steps in order and keeps a trace of each."""

    steps: list[AdaptivePartitionPlanDigestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptivePartitionPlanDigest) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptivePartitionPlanDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_partition_plan_digest_engine(flags: Registry) -> AdaptivePartitionPlanDigestEngine:
    return AdaptivePartitionPlanDigestEngine(
        steps=[RoundingAdaptivePartitionPlanDigestAdjuster(step=0.25), CapAdaptivePartitionPlanDigestAdjuster(cap=13425.0), FlaggedAdaptivePartitionPlanDigestAdjuster(flags=flags, flag="adaptive-partition-plan-digest-manual", percent=-9.7), AdaptivePartitionPlanDigestRateOffsetAdjuster(weight=0.17), PercentAdaptivePartitionPlanDigestAdjuster(percent=-2.3)],
        trace=[],
        floor=2.6,
        ceiling=81487.6,
    )


def adaptive_partition_plan_digest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.42
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def adaptive_partition_plan_digest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def adaptive_partition_plan_digest_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
