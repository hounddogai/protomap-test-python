"""Warehouse credit agreements: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class WarehouseCreditAgreementStatus(StrEnum):
    """Where a warehouse credit agreement is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WarehouseCreditAgreement:
    """The record of a warehouse credit agreement and its current status."""

    code: str
    label: str
    external_ref: str
    owner_id: str
    duration_minutes: int
    threshold: float
    amount: float
    weight: float
    approved: bool
    rate: float
    status: WarehouseCreditAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditAgreementStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditAgreementStatus) -> bool:
        match self.status:
            case WarehouseCreditAgreementStatus.CREATED:
                return next_ == WarehouseCreditAgreementStatus.VALIDATED or next_ == WarehouseCreditAgreementStatus.PUBLISHED
            case WarehouseCreditAgreementStatus.VALIDATED:
                return next_ == WarehouseCreditAgreementStatus.RETIRED
            case WarehouseCreditAgreementStatus.PUBLISHED:
                match next_:
                    case WarehouseCreditAgreementStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: WarehouseCreditAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_volume(self) -> float:
        return round(self.amount + self.rate, 2)

    def copy(self) -> WarehouseCreditAgreement:
        return WarehouseCreditAgreement(
            code=self.code,
            label=self.label,
            external_ref=self.external_ref,
            owner_id=self.owner_id,
            duration_minutes=self.duration_minutes,
            threshold=self.threshold,
            amount=self.amount,
            weight=self.weight,
            approved=self.approved,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_warehouse_credit_agreement(code: str, label: str) -> WarehouseCreditAgreement:
    """Starts a warehouse credit agreement in status created."""
    return WarehouseCreditAgreement(
        code=code,
        label=label,
        external_ref="",
        owner_id="",
        duration_minutes=0,
        threshold=0.0,
        amount=0.0,
        weight=0.0,
        approved=False,
        rate=0.0,
        status=WarehouseCreditAgreementStatus.CREATED,
    )


class WarehouseCreditAgreementRule(Protocol):
    """A rule a warehouse credit agreement must pass. Check returns its problems, or none."""

    def check(self, item: WarehouseCreditAgreement) -> list[str]: ...


@dataclass
class WarehouseCreditAgreementDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: WarehouseCreditAgreement) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WarehouseCreditAgreementRequiredLabelRule:
    message: str

    def check(self, item: WarehouseCreditAgreement) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditAgreementThresholdRangeRule:
    min: float
    max: float

    def check(self, item: WarehouseCreditAgreement) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WarehouseCreditAgreementValidator:
    """Runs every rule of a warehouse credit agreement."""

    rules: list[WarehouseCreditAgreementRule]

    def validate(self, item: WarehouseCreditAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WarehouseCreditAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WarehouseCreditAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_warehouse_credit_agreement_validator() -> WarehouseCreditAgreementValidator:
    return WarehouseCreditAgreementValidator(
        rules=[WarehouseCreditAgreementDurationMinutesRangeRule(min=86400, max=86400), WarehouseCreditAgreementRequiredLabelRule(message="warehouse credit agreement needs an entry"), WarehouseCreditAgreementThresholdRangeRule(min=5.5, max=415.3)],
    )


class WarehouseCreditAgreementModifier(Protocol):
    """One step of the warehouse credit agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WarehouseCreditAgreement, value: float) -> float: ...


@dataclass
class WarehouseCreditAgreementWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: WarehouseCreditAgreement, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class FlaggedWarehouseCreditAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WarehouseCreditAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumWarehouseCreditAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WarehouseCreditAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentWarehouseCreditAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WarehouseCreditAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapWarehouseCreditAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WarehouseCreditAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WarehouseCreditAgreementEngine:
    """Runs the warehouse credit agreement steps in order and keeps a trace of each."""

    steps: list[WarehouseCreditAgreementModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WarehouseCreditAgreement) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WarehouseCreditAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_warehouse_credit_agreement_engine(flags: Registry) -> WarehouseCreditAgreementEngine:
    return WarehouseCreditAgreementEngine(
        steps=[WarehouseCreditAgreementWeightOffsetAdjuster(weight=0.52), FlaggedWarehouseCreditAgreementAdjuster(flags=flags, flag="warehouse-credit-agreement-rolling", percent=-4.7), MinimumWarehouseCreditAgreementAdjuster(minimum=41.1), PercentWarehouseCreditAgreementAdjuster(percent=8.1), CapWarehouseCreditAgreementAdjuster(cap=40307.0)],
        trace=[],
        floor=3.2,
        ceiling=14259.0,
    )


def classify_warehouse_credit_agreement(score: float) -> str:
    """Names the band a warehouse credit agreement score falls in."""
    if score < 17.9:
        return "elevated"
    if score < 43.6:
        return "critical"
    return "low"


def warehouse_credit_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.19
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_warehouse_credit_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
