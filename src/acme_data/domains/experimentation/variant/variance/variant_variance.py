"""Variant variances: the record, its validation rules, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.digest.experiment_digest import (
    ExperimentDigest,
    experiment_digest_weight,
)
from acme_data.domains.experimentation.guardrail.group.default_guardrail_segment import (
    normalize_default_guardrail_segment_code,
)
from acme_data.domains.experimentation.guardrail.group.strict_guardrail_group import StrictGuardrailGroup
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class VariantVarianceStatus(StrEnum):
    """Where a variant variance is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class VariantVariance:
    """A variant variance. Its code is unique within a tenant."""

    code: str
    label: str
    quantity: int
    checksum: str
    score: float
    status: VariantVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantVarianceStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: VariantVarianceStatus) -> bool:
        match self.status:
            case VariantVarianceStatus.PROPOSED:
                return next_ == VariantVarianceStatus.WITHDRAWN
            case VariantVarianceStatus.APPROVED:
                return next_ == VariantVarianceStatus.REJECTED
            case VariantVarianceStatus.REJECTED:
                match next_:
                    case VariantVarianceStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: VariantVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_value(self) -> float:
        return round(float(self.quantity) * self.score, 2)

    def copy(self) -> VariantVariance:
        return VariantVariance(
            code=self.code,
            label=self.label,
            quantity=self.quantity,
            checksum=self.checksum,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_variant_variance(code: str, label: str) -> VariantVariance:
    """Starts a variant variance in status proposed."""
    return VariantVariance(
        code=code,
        label=label,
        quantity=0,
        checksum="",
        score=0.0,
        status=VariantVarianceStatus.PROPOSED,
    )


class VariantVarianceRule(Protocol):
    """A rule a variant variance must pass. Check returns its problems, or none."""

    def check(self, item: VariantVariance) -> list[str]: ...


@dataclass
class VariantVarianceChecksumLengthRule:
    max_length: int

    def check(self, item: VariantVariance) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class VariantVarianceRequiredLabelRule:
    message: str

    def check(self, item: VariantVariance) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantVarianceScoreRangeRule:
    min: float
    max: float

    def check(self, item: VariantVariance) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class VariantVarianceRequiredChecksumRule:
    message: str

    def check(self, item: VariantVariance) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantVarianceValidator:
    """Runs every rule of a variant variance."""

    rules: list[VariantVarianceRule]

    def validate(self, item: VariantVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: VariantVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[VariantVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_variant_variance_validator() -> VariantVarianceValidator:
    return VariantVarianceValidator(
        rules=[VariantVarianceChecksumLengthRule(max_length=64), VariantVarianceRequiredLabelRule(message="variant variance needs an entry"), VariantVarianceScoreRangeRule(min=3.2, max=3849.7), VariantVarianceRequiredChecksumRule(message="variant variance needs this field")],
    )


class VariantVarianceFactor(Protocol):
    """One step of the variant variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: VariantVariance, value: float) -> float: ...


@dataclass
class VariantVarianceScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: VariantVariance, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class PercentVariantVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: VariantVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapVariantVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: VariantVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredVariantVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: VariantVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingVariantVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: VariantVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelVariantVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: VariantVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class VariantVarianceEngine:
    """Runs the variant variance steps in order and keeps a trace of each."""

    steps: list[VariantVarianceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: VariantVariance) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[VariantVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_variant_variance_engine() -> VariantVarianceEngine:
    return VariantVarianceEngine(
        steps=[VariantVarianceScoreOffsetAdjuster(weight=0.77), PercentVariantVarianceAdjuster(percent=8.8), CapVariantVarianceAdjuster(cap=35501.0), TieredVariantVarianceAdjuster(bounds=[612.0, 7027.0], rates=[1.18, 1.19]), RoundingVariantVarianceAdjuster(step=0.1), LabelVariantVarianceAdjuster(factors={"south": 0.81, "online": 1.18})],
        trace=[],
        floor=1.2,
        ceiling=12524.1,
    )


@dataclass
class VariantVarianceView:
    """How screens and exports show a variant variance."""

    code: str
    label: str
    quantity_text: str
    checksum: str
    score_text: str
    status_label: str


def to_variant_variance_view(item: VariantVariance) -> VariantVarianceView:
    return VariantVarianceView(
        code=truncate(item.code, 120),
        label=item.label,
        quantity_text=str(item.quantity),
        checksum=item.checksum,
        score_text=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_variant_variance_views(items: list[VariantVariance]) -> list[VariantVarianceView]:
    views: list[VariantVarianceView] = []
    for item in items:
        views.append(to_variant_variance_view(item))
    return views


def sum_variant_variance_view(view: VariantVarianceView) -> float:
    parsed_quantity = int(view.quantity_text)
    parsed_score = float(view.score_text)
    return float(parsed_quantity) + parsed_score


def variant_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.73
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def variant_variance_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def variant_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def normalize_variant_variance_code(code: str) -> str:
    """Puts a variant variance code in its canonical VV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("VV-"):
        return clean
    return f"VV-{clean.replace(' ', '-')}"


def summarize_strict_guardrail_groups_for_variance(items: list[StrictGuardrailGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_variant_variances_from_group(items: list[StrictGuardrailGroup]) -> list[VariantVariance]:
    out: list[VariantVariance] = []
    for item in items:
        derived = new_variant_variance(item.code + "-copy", item.label())
        out.append(derived)
    return out


def score_variant_variance(item: VariantVariance) -> str:
    return normalize_default_guardrail_segment_code(item.code)


def summarize_experiment_digests_for_variance(items: list[ExperimentDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_variant_variances_from_digest(items: list[ExperimentDigest]) -> list[VariantVariance]:
    out: list[VariantVariance] = []
    for item in items:
        derived = new_variant_variance(item.code + "-draft", item.label())
        out.append(derived)
    return out


def settle_variant_variance(item: VariantVariance) -> float:
    return experiment_digest_weight(6, True)
