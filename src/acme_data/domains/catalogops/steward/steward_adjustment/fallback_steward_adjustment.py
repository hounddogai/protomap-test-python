"""Fallback steward adjustments: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class FallbackStewardAdjustmentStatus(StrEnum):
    """Where a fallback steward adjustment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FallbackStewardAdjustment:
    """One fallback steward adjustment, with what the planners need to act on it."""

    code: str
    title: str
    expires_at: int
    owner_id: str
    active: bool
    status: FallbackStewardAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackStewardAdjustmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FallbackStewardAdjustmentStatus) -> bool:
        match self.status:
            case FallbackStewardAdjustmentStatus.DRAFT:
                return next_ == FallbackStewardAdjustmentStatus.PENDING
            case FallbackStewardAdjustmentStatus.PENDING:
                match next_:
                    case FallbackStewardAdjustmentStatus.ACTIVE | FallbackStewardAdjustmentStatus.SUSPENDED:
                        return True
                return False
            case FallbackStewardAdjustmentStatus.ACTIVE:
                return next_ == FallbackStewardAdjustmentStatus.SUSPENDED
            case FallbackStewardAdjustmentStatus.SUSPENDED:
                return next_ == FallbackStewardAdjustmentStatus.CLOSED
        return False

    def move_to(self, next_: FallbackStewardAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback steward adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'fallback steward adjustment'} {self.code}"

    def measured_value(self) -> float:
        return float(self.expires_at)

    def copy(self) -> FallbackStewardAdjustment:
        return FallbackStewardAdjustment(
            code=self.code,
            title=self.title,
            expires_at=self.expires_at,
            owner_id=self.owner_id,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_steward_adjustment(code: str, title: str) -> FallbackStewardAdjustment:
    """Starts a fallback steward adjustment in status draft."""
    return FallbackStewardAdjustment(
        code=code,
        title=title,
        expires_at=0,
        owner_id="",
        active=False,
        status=FallbackStewardAdjustmentStatus.DRAFT,
    )


class FallbackStewardAdjustmentRule(Protocol):
    """A rule a fallback steward adjustment must pass. Check returns its problems, or none."""

    def check(self, item: FallbackStewardAdjustment) -> list[str]: ...


@dataclass
class FallbackStewardAdjustmentTitleLengthRule:
    max_length: int

    def check(self, item: FallbackStewardAdjustment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackStewardAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: FallbackStewardAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackStewardAdjustmentActiveGuardRule:
    limit: int

    def check(self, item: FallbackStewardAdjustment) -> list[str]:
        if item.active and item.expires_at > self.limit:
            return [f"expires at {item.expires_at} exceeds {self.limit} while active"]
        return []


@dataclass
class FallbackStewardAdjustmentValidator:
    """Runs every rule of a fallback steward adjustment."""

    rules: list[FallbackStewardAdjustmentRule]

    def validate(self, item: FallbackStewardAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackStewardAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackStewardAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_steward_adjustment_validator() -> FallbackStewardAdjustmentValidator:
    return FallbackStewardAdjustmentValidator(
        rules=[FallbackStewardAdjustmentTitleLengthRule(max_length=3600), FallbackStewardAdjustmentCodeLengthRule(max_length=1000), FallbackStewardAdjustmentActiveGuardRule(limit=3600)],
    )


class FallbackStewardAdjustmentModifier(Protocol):
    """One step of the fallback steward adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackStewardAdjustment, value: float) -> float: ...


@dataclass
class FallbackStewardAdjustmentExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: FallbackStewardAdjustment, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class TieredFallbackStewardAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackStewardAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleFallbackStewardAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: FallbackStewardAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumFallbackStewardAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackStewardAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentFallbackStewardAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackStewardAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackStewardAdjustmentEngine:
    """Runs the fallback steward adjustment steps in order and keeps a trace of each."""

    steps: list[FallbackStewardAdjustmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FallbackStewardAdjustment) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackStewardAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_fallback_steward_adjustment_engine() -> FallbackStewardAdjustmentEngine:
    return FallbackStewardAdjustmentEngine(
        steps=[FallbackStewardAdjustmentExpiresAtOffsetAdjuster(weight=0.24), TieredFallbackStewardAdjustmentAdjuster(bounds=[577.0, 4987.0], rates=[1.17, 0.92]), TitleFallbackStewardAdjustmentAdjuster(factors={"east": 1.02, "retail": 1.09, "online": 0.85}), MinimumFallbackStewardAdjustmentAdjuster(minimum=11.0), PercentFallbackStewardAdjustmentAdjuster(percent=24.0)],
        trace=[],
        floor=0.3,
        ceiling=98028.5,
    )


@dataclass
class FallbackStewardAdjustmentView:
    """How screens and exports show a fallback steward adjustment."""

    code_text: str
    title: str
    expires_at_text: str
    owner_id: str
    active_text: str
    status_label: str


def to_fallback_steward_adjustment_view(item: FallbackStewardAdjustment) -> FallbackStewardAdjustmentView:
    return FallbackStewardAdjustmentView(
        code_text=item.code,
        title=truncate(item.title, 120),
        expires_at_text=str(item.expires_at),
        owner_id=truncate(item.owner_id, 64),
        active_text=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_fallback_steward_adjustment_views(
    items: list[FallbackStewardAdjustment],
) -> list[FallbackStewardAdjustmentView]:
    views: list[FallbackStewardAdjustmentView] = []
    for item in items:
        views.append(to_fallback_steward_adjustment_view(item))
    return views


def sum_fallback_steward_adjustment_view(view: FallbackStewardAdjustmentView) -> float:
    parsed_expires_at = int(view.expires_at_text)
    return float(parsed_expires_at)


def probe_fallback_steward_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-steward-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def fallback_steward_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
