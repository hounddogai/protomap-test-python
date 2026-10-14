"""Strict deployment notices: the record, its calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class StrictDeploymentNoticeStatus(StrEnum):
    """Where a strict deployment notice is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class StrictDeploymentNotice:
    """A strict deployment notice as the deployment team keeps it."""

    code: str
    name: str
    model_id: str
    floor_value: float
    source: str
    sequence: int
    timezone: str
    region: str
    status: StrictDeploymentNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictDeploymentNoticeStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: StrictDeploymentNoticeStatus) -> bool:
        match self.status:
            case StrictDeploymentNoticeStatus.REQUESTED:
                return next_ == StrictDeploymentNoticeStatus.REVOKED or next_ == StrictDeploymentNoticeStatus.EXPIRED
            case StrictDeploymentNoticeStatus.GRANTED:
                return next_ == StrictDeploymentNoticeStatus.REVOKED
            case StrictDeploymentNoticeStatus.REVOKED:
                match next_:
                    case StrictDeploymentNoticeStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictDeploymentNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict deployment notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'strict deployment notice'} {self.code}"

    def adjusted_value(self) -> float:
        return round(self.floor_value + float(self.sequence), 2)

    def copy(self) -> StrictDeploymentNotice:
        return StrictDeploymentNotice(
            code=self.code,
            name=self.name,
            model_id=self.model_id,
            floor_value=self.floor_value,
            source=self.source,
            sequence=self.sequence,
            timezone=self.timezone,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_strict_deployment_notice(code: str, name: str) -> StrictDeploymentNotice:
    """Starts a strict deployment notice in status requested."""
    return StrictDeploymentNotice(
        code=code,
        name=name,
        model_id="",
        floor_value=0.0,
        source="",
        sequence=0,
        timezone="",
        region="",
        status=StrictDeploymentNoticeStatus.REQUESTED,
    )


class StrictDeploymentNoticeFactor(Protocol):
    """One step of the strict deployment notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictDeploymentNotice, value: float) -> float: ...


@dataclass
class PercentStrictDeploymentNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictDeploymentNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapStrictDeploymentNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictDeploymentNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumStrictDeploymentNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictDeploymentNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedStrictDeploymentNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictDeploymentNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictDeploymentNoticeEngine:
    """Runs the strict deployment notice steps in order and keeps a trace of each."""

    steps: list[StrictDeploymentNoticeFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictDeploymentNotice) -> float:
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

    def evaluate_all(self, items: list[StrictDeploymentNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_deployment_notice_engine(flags: Registry) -> StrictDeploymentNoticeEngine:
    return StrictDeploymentNoticeEngine(
        steps=[PercentStrictDeploymentNoticeAdjuster(percent=-7.4), CapStrictDeploymentNoticeAdjuster(cap=49016.0), MinimumStrictDeploymentNoticeAdjuster(minimum=14.3), FlaggedStrictDeploymentNoticeAdjuster(flags=flags, flag="strict-deployment-notice-batched", percent=4.7)],
        trace=[],
        floor=0.8,
        ceiling=36943.5,
    )


def merge_strict_deployment_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_strict_deployment_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-deployment-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_strict_deployment_notice(score: float) -> str:
    """Names the band a strict deployment notice score falls in."""
    if score < 56.9:
        return "elevated"
    if score < 99.6:
        return "minimal"
    return "low"


def strict_deployment_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
