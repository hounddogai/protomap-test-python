"""Tiered domain rules: the record, its validation rules, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.ledger.tag_policy_ledger import (
    TagPolicyLedger,
    tag_policy_ledger_bucket,
)
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class TieredDomainRuleStatus(StrEnum):
    """Where a tiered domain rule is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TieredDomainRule:
    """The record of a tiered domain rule and its current status."""

    code: str
    name: str
    region: str
    batch_size: int
    category: str
    description: str
    rate: float
    status: TieredDomainRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredDomainRuleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TieredDomainRuleStatus) -> bool:
        match self.status:
            case TieredDomainRuleStatus.REQUESTED:
                return next_ == TieredDomainRuleStatus.GRANTED
            case TieredDomainRuleStatus.GRANTED:
                match next_:
                    case TieredDomainRuleStatus.REVOKED | TieredDomainRuleStatus.EXPIRED:
                        return True
                return False
            case TieredDomainRuleStatus.REVOKED:
                match next_:
                    case TieredDomainRuleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredDomainRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered domain rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'tiered domain rule'} {self.code}"

    def effective_load(self) -> float:
        return round(self.rate * float(self.batch_size), 2)

    def copy(self) -> TieredDomainRule:
        return TieredDomainRule(
            code=self.code,
            name=self.name,
            region=self.region,
            batch_size=self.batch_size,
            category=self.category,
            description=self.description,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_tiered_domain_rule(code: str, name: str) -> TieredDomainRule:
    """Starts a tiered domain rule in status requested."""
    return TieredDomainRule(
        code=code,
        name=name,
        region="",
        batch_size=0,
        category="",
        description="",
        rate=0.0,
        status=TieredDomainRuleStatus.REQUESTED,
    )


class TieredDomainRuleRule(Protocol):
    """A rule a tiered domain rule must pass. Check returns its problems, or none."""

    def check(self, item: TieredDomainRule) -> list[str]: ...


@dataclass
class TieredDomainRuleRateRangeRule:
    min: float
    max: float

    def check(self, item: TieredDomainRule) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredDomainRuleRequiredRegionRule:
    message: str

    def check(self, item: TieredDomainRule) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredDomainRuleRegionLengthRule:
    max_length: int

    def check(self, item: TieredDomainRule) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredDomainRuleRequiredNameRule:
    message: str

    def check(self, item: TieredDomainRule) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredDomainRuleValidator:
    """Runs every rule of a tiered domain rule."""

    rules: list[TieredDomainRuleRule]

    def validate(self, item: TieredDomainRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredDomainRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredDomainRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_domain_rule_validator() -> TieredDomainRuleValidator:
    return TieredDomainRuleValidator(
        rules=[TieredDomainRuleRateRangeRule(min=2.8, max=595.6), TieredDomainRuleRequiredRegionRule(message="tiered domain rule needs an entry"), TieredDomainRuleRegionLengthRule(max_length=86400), TieredDomainRuleRequiredNameRule(message="tiered domain rule needs this field")],
    )


@dataclass
class TieredDomainRuleView:
    """How screens and exports show a tiered domain rule."""

    code_text: str
    name_text: str
    region_text: str
    batch_size: str
    category: str
    description: str
    rate: str
    status_label: str


def to_tiered_domain_rule_view(item: TieredDomainRule) -> TieredDomainRuleView:
    return TieredDomainRuleView(
        code_text=item.code,
        name_text=item.name,
        region_text=item.region,
        batch_size=str(item.batch_size),
        category=item.category,
        description=item.description,
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_domain_rule_views(items: list[TieredDomainRule]) -> list[TieredDomainRuleView]:
    views: list[TieredDomainRuleView] = []
    for item in items:
        views.append(to_tiered_domain_rule_view(item))
    return views


def sum_tiered_domain_rule_view(view: TieredDomainRuleView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_rate = float(view.rate)
    return float(parsed_batch_size) + parsed_rate


def tiered_domain_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.11
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def tiered_domain_rule_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_tag_policy_ledgers_for_rule(items: list[TagPolicyLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_tiered_domain_rules_from_ledger(items: list[TagPolicyLedger]) -> list[TieredDomainRule]:
    out: list[TieredDomainRule] = []
    for item in items:
        derived = new_tiered_domain_rule(item.code + "-next", item.label())
        out.append(derived)
    return out


def project_tiered_domain_rule(item: TieredDomainRule) -> str:
    return tag_policy_ledger_bucket(item.effective_load())
