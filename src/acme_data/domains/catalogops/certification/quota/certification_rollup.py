"""Certification rollups: the record, its validation rules, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.steward.adjustment.batched_steward_threshold import (
    batched_steward_threshold_weight,
)
from acme_data.domains.catalogops.steward.adjustment.steward_review import StewardReview
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class CertificationRollupStatus(StrEnum):
    """Where a certification rollup is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CertificationRollup:
    """The record of a certification rollup and its current status."""

    code: str
    name: str
    grace_days: int
    floor_value: float
    category: str
    archived: bool
    window_days: int
    threshold: float
    channel: str
    schema_version: int
    status: CertificationRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationRollupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CertificationRollupStatus) -> bool:
        match self.status:
            case CertificationRollupStatus.REQUESTED:
                match next_:
                    case CertificationRollupStatus.GRANTED | CertificationRollupStatus.REVOKED:
                        return True
                return False
            case CertificationRollupStatus.GRANTED:
                match next_:
                    case CertificationRollupStatus.EXPIRED:
                        return True
                return False
            case CertificationRollupStatus.REVOKED:
                return next_ == CertificationRollupStatus.EXPIRED
        return False

    def move_to(self, next_: CertificationRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'certification rollup'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(float(self.schema_version) + self.threshold, 2)

    def copy(self) -> CertificationRollup:
        return CertificationRollup(
            code=self.code,
            name=self.name,
            grace_days=self.grace_days,
            floor_value=self.floor_value,
            category=self.category,
            archived=self.archived,
            window_days=self.window_days,
            threshold=self.threshold,
            channel=self.channel,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_certification_rollup(code: str, name: str) -> CertificationRollup:
    """Starts a certification rollup in status requested."""
    return CertificationRollup(
        code=code,
        name=name,
        grace_days=0,
        floor_value=0.0,
        category="",
        archived=False,
        window_days=0,
        threshold=0.0,
        channel="",
        schema_version=0,
        status=CertificationRollupStatus.REQUESTED,
    )


class CertificationRollupRule(Protocol):
    """A rule a certification rollup must pass. Check returns its problems, or none."""

    def check(self, item: CertificationRollup) -> list[str]: ...


@dataclass
class CertificationRollupCodeLengthRule:
    max_length: int

    def check(self, item: CertificationRollup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationRollupFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: CertificationRollup) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CertificationRollupThresholdRangeRule:
    min: float
    max: float

    def check(self, item: CertificationRollup) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CertificationRollupCategoryLengthRule:
    max_length: int

    def check(self, item: CertificationRollup) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationRollupValidator:
    """Runs every rule of a certification rollup."""

    rules: list[CertificationRollupRule]

    def validate(self, item: CertificationRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CertificationRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_rollup_validator() -> CertificationRollupValidator:
    return CertificationRollupValidator(
        rules=[CertificationRollupCodeLengthRule(max_length=32), CertificationRollupFloorValueRangeRule(min=4.2, max=4573.0), CertificationRollupThresholdRangeRule(min=8.9, max=1259.3), CertificationRollupCategoryLengthRule(max_length=80)],
    )


class CertificationRollupAdjuster(Protocol):
    """One step of the certification rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CertificationRollup, value: float) -> float: ...


@dataclass
class RoundingCertificationRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CertificationRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredCertificationRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CertificationRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedCertificationRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CertificationRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CertificationRollupSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: CertificationRollup, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class CapCertificationRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CertificationRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumCertificationRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CertificationRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CertificationRollupEngine:
    """Runs the certification rollup steps in order and keeps a trace of each."""

    steps: list[CertificationRollupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CertificationRollup) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[CertificationRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_certification_rollup_engine(flags: Registry) -> CertificationRollupEngine:
    return CertificationRollupEngine(
        steps=[RoundingCertificationRollupAdjuster(step=0.25), TieredCertificationRollupAdjuster(bounds=[273.0, 4507.0, 6483.0, 8557.0], rates=[0.99, 1.16, 0.94, 1.07]), FlaggedCertificationRollupAdjuster(flags=flags, flag="certification-rollup-scheduled", percent=-4.7), CertificationRollupSchemaVersionOffsetAdjuster(weight=1.13), CapCertificationRollupAdjuster(cap=19399.0), MinimumCertificationRollupAdjuster(minimum=49.0)],
        trace=[],
        floor=2.0,
        ceiling=42661.9,
    )


def certification_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def certification_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def certification_rollup_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def certification_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 50220.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 50220.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_steward_reviews_for_rollup(items: list[StewardReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_certification_rollups_from_review(items: list[StewardReview]) -> list[CertificationRollup]:
    out: list[CertificationRollup] = []
    for item in items:
        derived = new_certification_rollup(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def classify_certification_rollup(item: CertificationRollup) -> float:
    return batched_steward_threshold_weight(6, True)
