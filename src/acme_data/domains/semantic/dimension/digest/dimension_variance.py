"""Dimension variances: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class DimensionVarianceStatus(StrEnum):
    """Where a dimension variance is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DimensionVariance:
    """A dimension variance as the dimension team keeps it."""

    code: str
    label: str
    schema_version: int
    summary: str
    feature_name: str
    phone: str
    partition: str
    floor_value: float
    status: DimensionVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionVarianceStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DimensionVarianceStatus) -> bool:
        match self.status:
            case DimensionVarianceStatus.REQUESTED:
                match next_:
                    case DimensionVarianceStatus.GRANTED:
                        return True
                return False
            case DimensionVarianceStatus.GRANTED:
                match next_:
                    case DimensionVarianceStatus.EXPIRED:
                        return True
                return False
            case DimensionVarianceStatus.REVOKED:
                return next_ == DimensionVarianceStatus.EXPIRED
        return False

    def move_to(self, next_: DimensionVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'dimension variance'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.schema_version) * self.floor_value, 2)

    def copy(self) -> DimensionVariance:
        return DimensionVariance(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            summary=self.summary,
            feature_name=self.feature_name,
            phone=self.phone,
            partition=self.partition,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_dimension_variance(code: str, label: str) -> DimensionVariance:
    """Starts a dimension variance in status requested."""
    return DimensionVariance(
        code=code,
        label=label,
        schema_version=0,
        summary="",
        feature_name="",
        phone="",
        partition="",
        floor_value=0.0,
        status=DimensionVarianceStatus.REQUESTED,
    )


class DimensionVarianceRule(Protocol):
    """A rule a dimension variance must pass. Check returns its problems, or none."""

    def check(self, item: DimensionVariance) -> list[str]: ...


@dataclass
class DimensionVarianceRequiredCodeRule:
    message: str

    def check(self, item: DimensionVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionVarianceCodePrefixRule:
    prefix: str

    def check(self, item: DimensionVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DimensionVarianceLabelLengthRule:
    max_length: int

    def check(self, item: DimensionVariance) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionVarianceRequiredSummaryRule:
    message: str

    def check(self, item: DimensionVariance) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionVarianceCodeLengthRule:
    max_length: int

    def check(self, item: DimensionVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionVarianceRequiredLabelRule:
    message: str

    def check(self, item: DimensionVariance) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionVarianceValidator:
    """Runs every rule of a dimension variance."""

    rules: list[DimensionVarianceRule]

    def validate(self, item: DimensionVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DimensionVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_variance_validator() -> DimensionVarianceValidator:
    return DimensionVarianceValidator(
        rules=[DimensionVarianceRequiredCodeRule(message="dimension variance needs this field"), DimensionVarianceCodePrefixRule(prefix="OPS"), DimensionVarianceLabelLengthRule(max_length=3600), DimensionVarianceRequiredSummaryRule(message="dimension variance needs a value"), DimensionVarianceCodeLengthRule(max_length=32), DimensionVarianceRequiredLabelRule(message="dimension variance needs an entry")],
    )


class DimensionVarianceFactor(Protocol):
    """One step of the dimension variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DimensionVariance, value: float) -> float: ...


@dataclass
class MinimumDimensionVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DimensionVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedDimensionVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DimensionVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentDimensionVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DimensionVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDimensionVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DimensionVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DimensionVarianceEngine:
    """Runs the dimension variance steps in order and keeps a trace of each."""

    steps: list[DimensionVarianceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DimensionVariance) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DimensionVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_dimension_variance_engine(flags: Registry) -> DimensionVarianceEngine:
    return DimensionVarianceEngine(
        steps=[MinimumDimensionVarianceAdjuster(minimum=30.6), FlaggedDimensionVarianceAdjuster(flags=flags, flag="dimension-variance-tiered", percent=-0.2), PercentDimensionVarianceAdjuster(percent=5.1), RoundingDimensionVarianceAdjuster(step=5.0)],
        trace=[],
        floor=4.1,
        ceiling=40875.1,
    )


def dimension_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.84
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_dimension_variance_code(code: str) -> str:
    """Puts a dimension variance code in its canonical DV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DV-"):
        return clean
    return f"DV-{clean.replace(' ', '-')}"


def dimension_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def classify_dimension_variance(score: float) -> str:
    """Names the band a dimension variance score falls in."""
    if score < 36.9:
        return "elevated"
    if score < 42.5:
        return "high"
    if score < 66.5:
        return "medium"
    if score < 96.9:
        return "critical"
    return "watch"
