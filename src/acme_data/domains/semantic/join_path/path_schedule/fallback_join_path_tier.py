"""Fallback join path tiers: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class FallbackJoinPathTierStatus(StrEnum):
    """Where a fallback join path tier is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FallbackJoinPathTier:
    """A fallback join path tier. Its code is unique within a tenant."""

    code: str
    label: str
    null_ratio: float
    schema_version: int
    row_count: int
    amount: float
    status: FallbackJoinPathTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackJoinPathTierStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FallbackJoinPathTierStatus) -> bool:
        match self.status:
            case FallbackJoinPathTierStatus.PLANNED:
                return next_ == FallbackJoinPathTierStatus.SCHEDULED or next_ == FallbackJoinPathTierStatus.IN_PROGRESS
            case FallbackJoinPathTierStatus.SCHEDULED:
                match next_:
                    case FallbackJoinPathTierStatus.CANCELLED:
                        return True
                return False
            case FallbackJoinPathTierStatus.IN_PROGRESS:
                match next_:
                    case FallbackJoinPathTierStatus.COMPLETED:
                        return True
                return False
            case FallbackJoinPathTierStatus.COMPLETED:
                match next_:
                    case FallbackJoinPathTierStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackJoinPathTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback join path tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_load(self) -> float:
        return round(float(self.row_count) - float(self.schema_version), 2)

    def copy(self) -> FallbackJoinPathTier:
        return FallbackJoinPathTier(
            code=self.code,
            label=self.label,
            null_ratio=self.null_ratio,
            schema_version=self.schema_version,
            row_count=self.row_count,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_fallback_join_path_tier(code: str, label: str) -> FallbackJoinPathTier:
    """Starts a fallback join path tier in status planned."""
    return FallbackJoinPathTier(
        code=code,
        label=label,
        null_ratio=0.0,
        schema_version=0,
        row_count=0,
        amount=0.0,
        status=FallbackJoinPathTierStatus.PLANNED,
    )


class FallbackJoinPathTierRule(Protocol):
    """A rule a fallback join path tier must pass. Check returns its problems, or none."""

    def check(self, item: FallbackJoinPathTier) -> list[str]: ...


@dataclass
class FallbackJoinPathTierRequiredCodeRule:
    message: str

    def check(self, item: FallbackJoinPathTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackJoinPathTierLabelLengthRule:
    max_length: int

    def check(self, item: FallbackJoinPathTier) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackJoinPathTierAllowedCodeRule:
    allowed: list[str]

    def check(self, item: FallbackJoinPathTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class FallbackJoinPathTierValidator:
    """Runs every rule of a fallback join path tier."""

    rules: list[FallbackJoinPathTierRule]

    def validate(self, item: FallbackJoinPathTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackJoinPathTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackJoinPathTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_join_path_tier_validator() -> FallbackJoinPathTierValidator:
    return FallbackJoinPathTierValidator(
        rules=[FallbackJoinPathTierRequiredCodeRule(message="fallback join path tier needs this field"), FallbackJoinPathTierLabelLengthRule(max_length=64), FallbackJoinPathTierAllowedCodeRule(allowed=["pending"])],
    )


class FallbackJoinPathTierFactor(Protocol):
    """One step of the fallback join path tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackJoinPathTier, value: float) -> float: ...


@dataclass
class FlaggedFallbackJoinPathTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackJoinPathTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentFallbackJoinPathTierAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackJoinPathTier, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumFallbackJoinPathTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackJoinPathTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FallbackJoinPathTierSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: FallbackJoinPathTier, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class RoundingFallbackJoinPathTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackJoinPathTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FallbackJoinPathTierEngine:
    """Runs the fallback join path tier steps in order and keeps a trace of each."""

    steps: list[FallbackJoinPathTierFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackJoinPathTier) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackJoinPathTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_join_path_tier_engine(flags: Registry) -> FallbackJoinPathTierEngine:
    return FallbackJoinPathTierEngine(
        steps=[FlaggedFallbackJoinPathTierAdjuster(flags=flags, flag="fallback-join-path-tier-global", percent=-8.7), PercentFallbackJoinPathTierAdjuster(percent=13.1), MinimumFallbackJoinPathTierAdjuster(minimum=49.1), FallbackJoinPathTierSchemaVersionOffsetAdjuster(weight=0.34), RoundingFallbackJoinPathTierAdjuster(step=1.0)],
        trace=[],
        floor=3.8,
        ceiling=48001.0,
    )


def fallback_join_path_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.07
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_fallback_join_path_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
