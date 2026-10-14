"""Lenient schema profiles: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.replay.allocation.adaptive_replay_allocation import (
    AdaptiveReplayAllocation,
    normalize_adaptive_replay_allocation_code,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class LenientSchemaProfileStatus(StrEnum):
    """Where a lenient schema profile is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LenientSchemaProfile:
    """The record of a lenient schema profile and its current status."""

    code: str
    name: str
    attempts: int
    discount: float
    currency: str
    batch_size: int
    partition: str
    status: LenientSchemaProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientSchemaProfileStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LenientSchemaProfileStatus) -> bool:
        match self.status:
            case LenientSchemaProfileStatus.IDLE:
                match next_:
                    case LenientSchemaProfileStatus.READY:
                        return True
                return False
            case LenientSchemaProfileStatus.WARMING:
                return next_ == LenientSchemaProfileStatus.READY or next_ == LenientSchemaProfileStatus.DRAINING
            case LenientSchemaProfileStatus.READY:
                return next_ == LenientSchemaProfileStatus.DRAINING
            case LenientSchemaProfileStatus.DRAINING:
                match next_:
                    case LenientSchemaProfileStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientSchemaProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient schema profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_volume(self) -> float:
        return round(float(self.attempts) * self.discount, 2)

    def copy(self) -> LenientSchemaProfile:
        return LenientSchemaProfile(
            code=self.code,
            name=self.name,
            attempts=self.attempts,
            discount=self.discount,
            currency=self.currency,
            batch_size=self.batch_size,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_lenient_schema_profile(code: str, name: str) -> LenientSchemaProfile:
    """Starts a lenient schema profile in status idle."""
    return LenientSchemaProfile(
        code=code,
        name=name,
        attempts=0,
        discount=0.0,
        currency="",
        batch_size=0,
        partition="",
        status=LenientSchemaProfileStatus.IDLE,
    )


class LenientSchemaProfileRule(Protocol):
    """A rule a lenient schema profile must pass. Check returns its problems, or none."""

    def check(self, item: LenientSchemaProfile) -> list[str]: ...


@dataclass
class LenientSchemaProfilePartitionLengthRule:
    max_length: int

    def check(self, item: LenientSchemaProfile) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientSchemaProfileRequiredCodeRule:
    message: str

    def check(self, item: LenientSchemaProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientSchemaProfileCodeLengthRule:
    max_length: int

    def check(self, item: LenientSchemaProfile) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientSchemaProfileValidator:
    """Runs every rule of a lenient schema profile."""

    rules: list[LenientSchemaProfileRule]

    def validate(self, item: LenientSchemaProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientSchemaProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientSchemaProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_schema_profile_validator() -> LenientSchemaProfileValidator:
    return LenientSchemaProfileValidator(
        rules=[LenientSchemaProfilePartitionLengthRule(max_length=32), LenientSchemaProfileRequiredCodeRule(message="lenient schema profile needs this field"), LenientSchemaProfileCodeLengthRule(max_length=86400)],
    )


class LenientSchemaProfileModifier(Protocol):
    """One step of the lenient schema profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientSchemaProfile, value: float) -> float: ...


@dataclass
class FlaggedLenientSchemaProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientSchemaProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameLenientSchemaProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: LenientSchemaProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentLenientSchemaProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientSchemaProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientSchemaProfileEngine:
    """Runs the lenient schema profile steps in order and keeps a trace of each."""

    steps: list[LenientSchemaProfileModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientSchemaProfile) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientSchemaProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_schema_profile_engine(flags: Registry) -> LenientSchemaProfileEngine:
    return LenientSchemaProfileEngine(
        steps=[FlaggedLenientSchemaProfileAdjuster(flags=flags, flag="lenient-schema-profile-fallback", percent=4.5), NameLenientSchemaProfileAdjuster(factors={"east": 1.11, "west": 0.82, "retail": 0.89}), PercentLenientSchemaProfileAdjuster(percent=-10.3)],
        trace=[],
        floor=0.8,
        ceiling=19262.7,
    )


@dataclass
class LenientSchemaProfileView:
    """How screens and exports show a lenient schema profile."""

    code: str
    name: str
    attempts_text: str
    discount: str
    currency: str
    batch_size: str
    partition: str
    status_label: str


def to_lenient_schema_profile_view(item: LenientSchemaProfile) -> LenientSchemaProfileView:
    return LenientSchemaProfileView(
        code=item.code,
        name=item.name,
        attempts_text=str(item.attempts),
        discount=format(item.discount, ".2f"),
        currency=truncate(item.currency, 40),
        batch_size=str(item.batch_size),
        partition=item.partition,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_schema_profile_views(items: list[LenientSchemaProfile]) -> list[LenientSchemaProfileView]:
    views: list[LenientSchemaProfileView] = []
    for item in items:
        views.append(to_lenient_schema_profile_view(item))
    return views


def sum_lenient_schema_profile_view(view: LenientSchemaProfileView) -> float:
    parsed_attempts = int(view.attempts_text)
    parsed_discount = float(view.discount)
    parsed_batch_size = int(view.batch_size)
    return float(parsed_attempts) + parsed_discount + float(parsed_batch_size)


def merge_lenient_schema_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_lenient_schema_profile(score: float) -> str:
    """Names the band a lenient schema profile score falls in."""
    if score < 14.7:
        return "critical"
    if score < 28.1:
        return "elevated"
    if score < 49.6:
        return "medium"
    if score < 69.8:
        return "low"
    return "high"


def summarize_adaptive_replay_allocations_for_profile(items: list[AdaptiveReplayAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_lenient_schema_profiles_from_allocation(
    items: list[AdaptiveReplayAllocation],
) -> list[LenientSchemaProfile]:
    out: list[LenientSchemaProfile] = []
    for item in items:
        derived = new_lenient_schema_profile(item.code + "-copy", item.label())
        out.append(derived)
    return out


def reconcile_lenient_schema_profile(item: LenientSchemaProfile) -> str:
    return normalize_adaptive_replay_allocation_code(item.code)
