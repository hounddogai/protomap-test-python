"""Adaptive profile audits: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class AdaptiveProfileAuditStatus(StrEnum):
    """Where a adaptive profile audit is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AdaptiveProfileAudit:
    """One adaptive profile audit, with what the planners need to act on it."""

    code: str
    title: str
    starts_at: int
    grace_days: int
    minimum: float
    drift: float
    null_ratio: float
    ratio: float
    status: AdaptiveProfileAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveProfileAuditStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AdaptiveProfileAuditStatus) -> bool:
        match self.status:
            case AdaptiveProfileAuditStatus.PROPOSED:
                return next_ == AdaptiveProfileAuditStatus.WITHDRAWN
            case AdaptiveProfileAuditStatus.APPROVED:
                return next_ == AdaptiveProfileAuditStatus.REJECTED or next_ == AdaptiveProfileAuditStatus.WITHDRAWN
            case AdaptiveProfileAuditStatus.REJECTED:
                return next_ == AdaptiveProfileAuditStatus.WITHDRAWN
        return False

    def move_to(self, next_: AdaptiveProfileAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive profile audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_exposure(self) -> float:
        return round(self.minimum + self.ratio, 2)

    def copy(self) -> AdaptiveProfileAudit:
        return AdaptiveProfileAudit(
            code=self.code,
            title=self.title,
            starts_at=self.starts_at,
            grace_days=self.grace_days,
            minimum=self.minimum,
            drift=self.drift,
            null_ratio=self.null_ratio,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_profile_audit(code: str, title: str) -> AdaptiveProfileAudit:
    """Starts a adaptive profile audit in status proposed."""
    return AdaptiveProfileAudit(
        code=code,
        title=title,
        starts_at=0,
        grace_days=0,
        minimum=0.0,
        drift=0.0,
        null_ratio=0.0,
        ratio=0.0,
        status=AdaptiveProfileAuditStatus.PROPOSED,
    )


class AdaptiveProfileAuditRule(Protocol):
    """A rule a adaptive profile audit must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveProfileAudit) -> list[str]: ...


@dataclass
class AdaptiveProfileAuditStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveProfileAudit) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveProfileAuditRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveProfileAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveProfileAuditAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AdaptiveProfileAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class AdaptiveProfileAuditCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveProfileAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveProfileAuditValidator:
    """Runs every rule of a adaptive profile audit."""

    rules: list[AdaptiveProfileAuditRule]

    def validate(self, item: AdaptiveProfileAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveProfileAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveProfileAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_profile_audit_validator() -> AdaptiveProfileAuditValidator:
    return AdaptiveProfileAuditValidator(
        rules=[AdaptiveProfileAuditStartsAtRangeRule(min=64, max=64), AdaptiveProfileAuditRequiredCodeRule(message="adaptive profile audit needs a value"), AdaptiveProfileAuditAllowedCodeRule(allowed=[]), AdaptiveProfileAuditCodeLengthRule(max_length=3600)],
    )


class AdaptiveProfileAuditFactor(Protocol):
    """One step of the adaptive profile audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveProfileAudit, value: float) -> float: ...


@dataclass
class RoundingAdaptiveProfileAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveProfileAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumAdaptiveProfileAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveProfileAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedAdaptiveProfileAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveProfileAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapAdaptiveProfileAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveProfileAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredAdaptiveProfileAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveProfileAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AdaptiveProfileAuditRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: AdaptiveProfileAudit, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class AdaptiveProfileAuditEngine:
    """Runs the adaptive profile audit steps in order and keeps a trace of each."""

    steps: list[AdaptiveProfileAuditFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveProfileAudit) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveProfileAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_profile_audit_engine(flags: Registry) -> AdaptiveProfileAuditEngine:
    return AdaptiveProfileAuditEngine(
        steps=[RoundingAdaptiveProfileAuditAdjuster(step=0.5), MinimumAdaptiveProfileAuditAdjuster(minimum=48.8), FlaggedAdaptiveProfileAuditAdjuster(flags=flags, flag="adaptive-profile-audit-strict", percent=2.3), CapAdaptiveProfileAuditAdjuster(cap=5865.0), TieredAdaptiveProfileAuditAdjuster(bounds=[3081.0, 3503.0, 8745.0], rates=[1.06, 1.11, 0.87]), AdaptiveProfileAuditRatioOffsetAdjuster(weight=0.64)],
        trace=[],
        floor=4.6,
        ceiling=16926.3,
    )


def adaptive_profile_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def adaptive_profile_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.38
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def adaptive_profile_audit_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
