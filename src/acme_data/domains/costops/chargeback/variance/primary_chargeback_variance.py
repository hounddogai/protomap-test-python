"""Primary chargeback variances: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class PrimaryChargebackVarianceStatus(StrEnum):
    """Where a primary chargeback variance is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PrimaryChargebackVariance:
    """A primary chargeback variance. Its code is unique within a tenant."""

    code: str
    name: str
    minimum: float
    summary: str
    maximum: float
    segment: str
    region: str
    active: bool
    partition: str
    status: PrimaryChargebackVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryChargebackVarianceStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PrimaryChargebackVarianceStatus) -> bool:
        match self.status:
            case PrimaryChargebackVarianceStatus.IDLE:
                return next_ == PrimaryChargebackVarianceStatus.STOPPED
            case PrimaryChargebackVarianceStatus.WARMING:
                match next_:
                    case PrimaryChargebackVarianceStatus.STOPPED:
                        return True
                return False
            case PrimaryChargebackVarianceStatus.READY:
                match next_:
                    case PrimaryChargebackVarianceStatus.DRAINING:
                        return True
                return False
            case PrimaryChargebackVarianceStatus.DRAINING:
                return next_ == PrimaryChargebackVarianceStatus.STOPPED
        return False

    def move_to(self, next_: PrimaryChargebackVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary chargeback variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_load(self) -> float:
        return round(self.maximum * self.minimum, 2)

    def copy(self) -> PrimaryChargebackVariance:
        return PrimaryChargebackVariance(
            code=self.code,
            name=self.name,
            minimum=self.minimum,
            summary=self.summary,
            maximum=self.maximum,
            segment=self.segment,
            region=self.region,
            active=self.active,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_primary_chargeback_variance(code: str, name: str) -> PrimaryChargebackVariance:
    """Starts a primary chargeback variance in status idle."""
    return PrimaryChargebackVariance(
        code=code,
        name=name,
        minimum=0.0,
        summary="",
        maximum=0.0,
        segment="",
        region="",
        active=False,
        partition="",
        status=PrimaryChargebackVarianceStatus.IDLE,
    )


class PrimaryChargebackVarianceRule(Protocol):
    """A rule a primary chargeback variance must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryChargebackVariance) -> list[str]: ...


@dataclass
class PrimaryChargebackVarianceRequiredSegmentRule:
    message: str

    def check(self, item: PrimaryChargebackVariance) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryChargebackVarianceRequiredSummaryRule:
    message: str

    def check(self, item: PrimaryChargebackVariance) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryChargebackVarianceNameLengthRule:
    max_length: int

    def check(self, item: PrimaryChargebackVariance) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryChargebackVarianceMinimumRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryChargebackVariance) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryChargebackVarianceValidator:
    """Runs every rule of a primary chargeback variance."""

    rules: list[PrimaryChargebackVarianceRule]

    def validate(self, item: PrimaryChargebackVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryChargebackVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryChargebackVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_chargeback_variance_validator() -> PrimaryChargebackVarianceValidator:
    return PrimaryChargebackVarianceValidator(
        rules=[PrimaryChargebackVarianceRequiredSegmentRule(message="primary chargeback variance needs an entry"), PrimaryChargebackVarianceRequiredSummaryRule(message="primary chargeback variance needs this field"), PrimaryChargebackVarianceNameLengthRule(max_length=255), PrimaryChargebackVarianceMinimumRangeRule(min=5.8, max=4833.5)],
    )


def primary_chargeback_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.47
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def primary_chargeback_variance_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
