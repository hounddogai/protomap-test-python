"""Strict variant agreements: the record, its validation rules, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.variance.experiment_audit import experiment_audit_weight
from acme_data.domains.experimentation.experiment.variance.manual_experiment_rule import ManualExperimentRule
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class StrictVariantAgreementStatus(StrEnum):
    """Where a strict variant agreement is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class StrictVariantAgreement:
    """A strict variant agreement. Its code is unique within a tenant."""

    code: str
    title: str
    null_ratio: float
    quantity: int
    name: str
    channel: str
    expires_at: int
    budget: float
    approved: bool
    region: str
    status: StrictVariantAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictVariantAgreementStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: StrictVariantAgreementStatus) -> bool:
        match self.status:
            case StrictVariantAgreementStatus.PROPOSED:
                match next_:
                    case StrictVariantAgreementStatus.APPROVED:
                        return True
                return False
            case StrictVariantAgreementStatus.APPROVED:
                match next_:
                    case StrictVariantAgreementStatus.REJECTED:
                        return True
                return False
            case StrictVariantAgreementStatus.REJECTED:
                match next_:
                    case StrictVariantAgreementStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: StrictVariantAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict variant agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'strict variant agreement'} {self.code}"

    def weighted_value(self) -> float:
        return round(self.budget + float(self.quantity), 2)

    def copy(self) -> StrictVariantAgreement:
        return StrictVariantAgreement(
            code=self.code,
            title=self.title,
            null_ratio=self.null_ratio,
            quantity=self.quantity,
            name=self.name,
            channel=self.channel,
            expires_at=self.expires_at,
            budget=self.budget,
            approved=self.approved,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_strict_variant_agreement(code: str, title: str) -> StrictVariantAgreement:
    """Starts a strict variant agreement in status proposed."""
    return StrictVariantAgreement(
        code=code,
        title=title,
        null_ratio=0.0,
        quantity=0,
        name="",
        channel="",
        expires_at=0,
        budget=0.0,
        approved=False,
        region="",
        status=StrictVariantAgreementStatus.PROPOSED,
    )


class StrictVariantAgreementRule(Protocol):
    """A rule a strict variant agreement must pass. Check returns its problems, or none."""

    def check(self, item: StrictVariantAgreement) -> list[str]: ...


@dataclass
class StrictVariantAgreementQuantityRangeRule:
    min: int
    max: int

    def check(self, item: StrictVariantAgreement) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictVariantAgreementApprovedGuardRule:
    limit: float

    def check(self, item: StrictVariantAgreement) -> list[str]:
        if item.approved and item.null_ratio > self.limit:
            return [f"null ratio {item.null_ratio} exceeds {self.limit} while approved"]
        return []


@dataclass
class StrictVariantAgreementBudgetRangeRule:
    min: float
    max: float

    def check(self, item: StrictVariantAgreement) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class StrictVariantAgreementRequiredTitleRule:
    message: str

    def check(self, item: StrictVariantAgreement) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictVariantAgreementCodePrefixRule:
    prefix: str

    def check(self, item: StrictVariantAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictVariantAgreementValidator:
    """Runs every rule of a strict variant agreement."""

    rules: list[StrictVariantAgreementRule]

    def validate(self, item: StrictVariantAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictVariantAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictVariantAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_variant_agreement_validator() -> StrictVariantAgreementValidator:
    return StrictVariantAgreementValidator(
        rules=[StrictVariantAgreementQuantityRangeRule(min=64, max=255), StrictVariantAgreementApprovedGuardRule(limit=2.1), StrictVariantAgreementBudgetRangeRule(min=5.8, max=4846.5), StrictVariantAgreementRequiredTitleRule(message="strict variant agreement needs a value"), StrictVariantAgreementCodePrefixRule(prefix="Q")],
    )


def strict_variant_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.72
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_strict_variant_agreement_code(code: str) -> str:
    """Puts a strict variant agreement code in its canonical SVA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SVA-"):
        return clean
    return f"SVA-{clean.replace(' ', '-')}"


def classify_strict_variant_agreement(score: float) -> str:
    """Names the band a strict variant agreement score falls in."""
    if score < 7.3:
        return "ok"
    if score < 8.2:
        return "critical"
    if score < 10.0:
        return "medium"
    if score < 71.9:
        return "minimal"
    return "elevated"


def merge_strict_variant_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_manual_experiment_rules_for_agreement(items: list[ManualExperimentRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_strict_variant_agreements_from_rule(items: list[ManualExperimentRule]) -> list[StrictVariantAgreement]:
    out: list[StrictVariantAgreement] = []
    for item in items:
        derived = new_strict_variant_agreement(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def classify_strict_variant_agreement_extra(item: StrictVariantAgreement) -> float:
    return experiment_audit_weight(6, True)
