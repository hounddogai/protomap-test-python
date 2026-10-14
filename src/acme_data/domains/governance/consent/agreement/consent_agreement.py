"""Consent agreements: the record, its validation rules, calculation, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.request_entry.adaptive_access_request_entry import (
    AdaptiveAccessRequestEntry,
)
from acme_data.domains.governance.access_request.request_entry.tiered_access_request_entry import (
    classify_tiered_access_request_entry,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ConsentAgreementStatus(StrEnum):
    """Where a consent agreement is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ConsentAgreement:
    """A consent agreement. Its code is unique within a tenant."""

    code: str
    label: str
    minimum: float
    unit: str
    budget: float
    null_ratio: float
    freshness_hours: int
    column: str
    ceiling: float
    status: ConsentAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentAgreementStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ConsentAgreementStatus) -> bool:
        match self.status:
            case ConsentAgreementStatus.REQUESTED:
                return next_ == ConsentAgreementStatus.REVOKED
            case ConsentAgreementStatus.GRANTED:
                match next_:
                    case ConsentAgreementStatus.REVOKED | ConsentAgreementStatus.EXPIRED:
                        return True
                return False
            case ConsentAgreementStatus.REVOKED:
                return next_ == ConsentAgreementStatus.EXPIRED
        return False

    def move_to(self, next_: ConsentAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'consent agreement'} {self.code}"

    def adjusted_value(self) -> float:
        return round(self.null_ratio - self.ceiling, 2)

    def copy(self) -> ConsentAgreement:
        return ConsentAgreement(
            code=self.code,
            label=self.label,
            minimum=self.minimum,
            unit=self.unit,
            budget=self.budget,
            null_ratio=self.null_ratio,
            freshness_hours=self.freshness_hours,
            column=self.column,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_consent_agreement(code: str, label: str) -> ConsentAgreement:
    """Starts a consent agreement in status requested."""
    return ConsentAgreement(
        code=code,
        label=label,
        minimum=0.0,
        unit="",
        budget=0.0,
        null_ratio=0.0,
        freshness_hours=0,
        column="",
        ceiling=0.0,
        status=ConsentAgreementStatus.REQUESTED,
    )


class ConsentAgreementRule(Protocol):
    """A rule a consent agreement must pass. Check returns its problems, or none."""

    def check(self, item: ConsentAgreement) -> list[str]: ...


@dataclass
class ConsentAgreementFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: ConsentAgreement) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConsentAgreementAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ConsentAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class ConsentAgreementColumnLengthRule:
    max_length: int

    def check(self, item: ConsentAgreement) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentAgreementValidator:
    """Runs every rule of a consent agreement."""

    rules: list[ConsentAgreementRule]

    def validate(self, item: ConsentAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsentAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsentAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consent_agreement_validator() -> ConsentAgreementValidator:
    return ConsentAgreementValidator(
        rules=[ConsentAgreementFreshnessHoursRangeRule(min=1000, max=3600), ConsentAgreementAllowedCodeRule(allowed=["manual"]), ConsentAgreementColumnLengthRule(max_length=32)],
    )


class ConsentAgreementFactor(Protocol):
    """One step of the consent agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsentAgreement, value: float) -> float: ...


@dataclass
class PercentConsentAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConsentAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumConsentAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConsentAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedConsentAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConsentAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredConsentAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConsentAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class UnitConsentAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: ConsentAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingConsentAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConsentAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ConsentAgreementEngine:
    """Runs the consent agreement steps in order and keeps a trace of each."""

    steps: list[ConsentAgreementFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ConsentAgreement) -> float:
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

    def evaluate_all(self, items: list[ConsentAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_consent_agreement_engine(flags: Registry) -> ConsentAgreementEngine:
    return ConsentAgreementEngine(
        steps=[PercentConsentAgreementAdjuster(percent=-2.6), MinimumConsentAgreementAdjuster(minimum=39.5), FlaggedConsentAgreementAdjuster(flags=flags, flag="consent-agreement-pending", percent=-4.7), TieredConsentAgreementAdjuster(bounds=[235.0, 4850.0, 7354.0, 7501.0], rates=[0.82, 1.03, 1.19, 0.89]), UnitConsentAgreementAdjuster(factors={"north": 1.05}), RoundingConsentAgreementAdjuster(step=1.0)],
        trace=[],
        floor=2.4,
        ceiling=53172.6,
    )


def normalize_consent_agreement_code(code: str) -> str:
    """Puts a consent agreement code in its canonical CA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CA-"):
        return clean
    return f"CA-{clean.replace(' ', '-')}"


def classify_consent_agreement(score: float) -> str:
    """Names the band a consent agreement score falls in."""
    if score < 11.5:
        return "elevated"
    if score < 19.7:
        return "minimal"
    return "medium"


def merge_consent_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_adaptive_access_request_entries_for_agreement(
    items: list[AdaptiveAccessRequestEntry],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_consent_agreements_from_entry(items: list[AdaptiveAccessRequestEntry]) -> list[ConsentAgreement]:
    out: list[ConsentAgreement] = []
    for item in items:
        derived = new_consent_agreement(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def score_consent_agreement(item: ConsentAgreement) -> str:
    return classify_tiered_access_request_entry(item.adjusted_value())
