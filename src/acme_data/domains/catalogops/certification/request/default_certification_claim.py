"""Default certification claims: the record, its validation rules, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.legacy_classification_preference.lenient_classification_schedule import (
    classify_lenient_classification_schedule,
)
from acme_data.domains.catalogops.classification.legacy_classification_preference.strict_classification_preference import (
    StrictClassificationPreference,
)
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize


class DefaultCertificationClaimStatus(StrEnum):
    """Where a default certification claim is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DefaultCertificationClaim:
    """A default certification claim as the certification team keeps it."""

    code: str
    label: str
    row_count: int
    source: str
    contact_email: str
    active: bool
    status: DefaultCertificationClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultCertificationClaimStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DefaultCertificationClaimStatus) -> bool:
        match self.status:
            case DefaultCertificationClaimStatus.DRAFT:
                match next_:
                    case DefaultCertificationClaimStatus.SUSPENDED:
                        return True
                return False
            case DefaultCertificationClaimStatus.PENDING:
                return next_ == DefaultCertificationClaimStatus.SUSPENDED or next_ == DefaultCertificationClaimStatus.CLOSED
            case DefaultCertificationClaimStatus.ACTIVE:
                match next_:
                    case DefaultCertificationClaimStatus.SUSPENDED | DefaultCertificationClaimStatus.CLOSED:
                        return True
                return False
            case DefaultCertificationClaimStatus.SUSPENDED:
                return next_ == DefaultCertificationClaimStatus.CLOSED
        return False

    def move_to(self, next_: DefaultCertificationClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default certification claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return float(self.row_count)

    def copy(self) -> DefaultCertificationClaim:
        return DefaultCertificationClaim(
            code=self.code,
            label=self.label,
            row_count=self.row_count,
            source=self.source,
            contact_email=self.contact_email,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_default_certification_claim(code: str, label: str) -> DefaultCertificationClaim:
    """Starts a default certification claim in status draft."""
    return DefaultCertificationClaim(
        code=code,
        label=label,
        row_count=0,
        source="",
        contact_email="",
        active=False,
        status=DefaultCertificationClaimStatus.DRAFT,
    )


class DefaultCertificationClaimRule(Protocol):
    """A rule a default certification claim must pass. Check returns its problems, or none."""

    def check(self, item: DefaultCertificationClaim) -> list[str]: ...


@dataclass
class DefaultCertificationClaimRequiredSourceRule:
    message: str

    def check(self, item: DefaultCertificationClaim) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultCertificationClaimCodePrefixRule:
    prefix: str

    def check(self, item: DefaultCertificationClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultCertificationClaimRowCountRangeRule:
    min: int
    max: int

    def check(self, item: DefaultCertificationClaim) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultCertificationClaimCodeLengthRule:
    max_length: int

    def check(self, item: DefaultCertificationClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultCertificationClaimRequiredLabelRule:
    message: str

    def check(self, item: DefaultCertificationClaim) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultCertificationClaimRequiredCodeRule:
    message: str

    def check(self, item: DefaultCertificationClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultCertificationClaimValidator:
    """Runs every rule of a default certification claim."""

    rules: list[DefaultCertificationClaimRule]

    def validate(self, item: DefaultCertificationClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultCertificationClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultCertificationClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_certification_claim_validator() -> DefaultCertificationClaimValidator:
    return DefaultCertificationClaimValidator(
        rules=[DefaultCertificationClaimRequiredSourceRule(message="default certification claim needs an entry"), DefaultCertificationClaimCodePrefixRule(prefix="OPS"), DefaultCertificationClaimRowCountRangeRule(min=32, max=3600), DefaultCertificationClaimCodeLengthRule(max_length=16), DefaultCertificationClaimRequiredLabelRule(message="default certification claim needs this field"), DefaultCertificationClaimRequiredCodeRule(message="default certification claim needs a value")],
    )


class DefaultCertificationClaimFactor(Protocol):
    """One step of the default certification claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultCertificationClaim, value: float) -> float: ...


@dataclass
class MinimumDefaultCertificationClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultCertificationClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentDefaultCertificationClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultCertificationClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultCertificationClaimRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: DefaultCertificationClaim, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class FlaggedDefaultCertificationClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultCertificationClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDefaultCertificationClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultCertificationClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DefaultCertificationClaimEngine:
    """Runs the default certification claim steps in order and keeps a trace of each."""

    steps: list[DefaultCertificationClaimFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DefaultCertificationClaim) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[DefaultCertificationClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_default_certification_claim_engine(flags: Registry) -> DefaultCertificationClaimEngine:
    return DefaultCertificationClaimEngine(
        steps=[MinimumDefaultCertificationClaimAdjuster(minimum=38.7), PercentDefaultCertificationClaimAdjuster(percent=10.9), DefaultCertificationClaimRowCountOffsetAdjuster(weight=1.61), FlaggedDefaultCertificationClaimAdjuster(flags=flags, flag="default-certification-claim-manual", percent=-0.8), TieredDefaultCertificationClaimAdjuster(bounds=[3995.0, 4569.0, 7324.0], rates=[0.85, 1.03, 1.17])],
        trace=[],
        floor=0.8,
        ceiling=49682.4,
    )


def default_certification_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 12726.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 12726.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_default_certification_claim_code(code: str) -> str:
    """Puts a default certification claim code in its canonical DCC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DCC-"):
        return clean
    return f"DCC-{clean.replace(' ', '-')}"


def summarize_strict_classification_preferences_for_claim(
    items: list[StrictClassificationPreference],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_default_certification_claims_from_preference(
    items: list[StrictClassificationPreference],
) -> list[DefaultCertificationClaim]:
    out: list[DefaultCertificationClaim] = []
    for item in items:
        derived = new_default_certification_claim(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def plan_default_certification_claim(item: DefaultCertificationClaim) -> str:
    return classify_lenient_classification_schedule(item.measured_value())
