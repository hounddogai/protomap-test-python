"""Rule set agreements: the record, its validation rules, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.notice.expectation_checkpoint import (
    ExpectationCheckpoint,
    normalize_expectation_checkpoint_code,
)
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RuleSetAgreementStatus(StrEnum):
    """Where a rule set agreement is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RuleSetAgreement:
    """A rule set agreement as the rule set team keeps it."""

    code: str
    title: str
    created_at: int
    contact_email: str
    amount: float
    owner_team: str
    status: RuleSetAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetAgreementStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RuleSetAgreementStatus) -> bool:
        match self.status:
            case RuleSetAgreementStatus.OPEN:
                match next_:
                    case RuleSetAgreementStatus.RESOLVED | RuleSetAgreementStatus.REOPENED:
                        return True
                return False
            case RuleSetAgreementStatus.IN_REVIEW:
                return next_ == RuleSetAgreementStatus.ARCHIVED
            case RuleSetAgreementStatus.RESOLVED:
                match next_:
                    case RuleSetAgreementStatus.REOPENED:
                        return True
                return False
            case RuleSetAgreementStatus.REOPENED:
                match next_:
                    case RuleSetAgreementStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RuleSetAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_total(self) -> float:
        return round(self.amount * float(self.created_at), 2)

    def copy(self) -> RuleSetAgreement:
        return RuleSetAgreement(
            code=self.code,
            title=self.title,
            created_at=self.created_at,
            contact_email=self.contact_email,
            amount=self.amount,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_rule_set_agreement(code: str, title: str) -> RuleSetAgreement:
    """Starts a rule set agreement in status open."""
    return RuleSetAgreement(
        code=code,
        title=title,
        created_at=0,
        contact_email="",
        amount=0.0,
        owner_team="",
        status=RuleSetAgreementStatus.OPEN,
    )


class RuleSetAgreementRule(Protocol):
    """A rule a rule set agreement must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetAgreement) -> list[str]: ...


@dataclass
class RuleSetAgreementRequiredOwnerTeamRule:
    message: str

    def check(self, item: RuleSetAgreement) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetAgreementTitleLengthRule:
    max_length: int

    def check(self, item: RuleSetAgreement) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetAgreementRequiredContactEmailRule:
    message: str

    def check(self, item: RuleSetAgreement) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetAgreementRequiredTitleRule:
    message: str

    def check(self, item: RuleSetAgreement) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetAgreementValidator:
    """Runs every rule of a rule set agreement."""

    rules: list[RuleSetAgreementRule]

    def validate(self, item: RuleSetAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RuleSetAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_agreement_validator() -> RuleSetAgreementValidator:
    return RuleSetAgreementValidator(
        rules=[RuleSetAgreementRequiredOwnerTeamRule(message="rule set agreement needs this field"), RuleSetAgreementTitleLengthRule(max_length=16), RuleSetAgreementRequiredContactEmailRule(message="rule set agreement needs an entry"), RuleSetAgreementRequiredTitleRule(message="rule set agreement needs this field")],
    )


class RuleSetAgreementStep(Protocol):
    """One step of the rule set agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RuleSetAgreement, value: float) -> float: ...


@dataclass
class FlaggedRuleSetAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RuleSetAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRuleSetAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RuleSetAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredRuleSetAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RuleSetAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RuleSetAgreementEngine:
    """Runs the rule set agreement steps in order and keeps a trace of each."""

    steps: list[RuleSetAgreementStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RuleSetAgreement) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[RuleSetAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rule_set_agreement_engine(flags: Registry) -> RuleSetAgreementEngine:
    return RuleSetAgreementEngine(
        steps=[FlaggedRuleSetAgreementAdjuster(flags=flags, flag="rule-set-agreement-tiered", percent=5.9), MinimumRuleSetAgreementAdjuster(minimum=31.4), TieredRuleSetAgreementAdjuster(bounds=[1961.0, 7589.0, 9704.0], rates=[0.8, 0.98, 0.96])],
        trace=[],
        floor=1.2,
        ceiling=78083.9,
    )


@dataclass
class RuleSetAgreementView:
    """How screens and exports show a rule set agreement."""

    code: str
    title: str
    created_at_text: str
    contact_email: str
    amount_text: str
    owner_team_text: str
    status_label: str


def to_rule_set_agreement_view(item: RuleSetAgreement) -> RuleSetAgreementView:
    return RuleSetAgreementView(
        code=item.code,
        title=truncate(item.title, 80),
        created_at_text=str(item.created_at),
        contact_email=truncate(item.contact_email, 80),
        amount_text=format(item.amount, ".2f"),
        owner_team_text=truncate(item.owner_team, 64),
        status_label=f"{item.status}".upper(),
    )


def to_rule_set_agreement_views(items: list[RuleSetAgreement]) -> list[RuleSetAgreementView]:
    views: list[RuleSetAgreementView] = []
    for item in items:
        views.append(to_rule_set_agreement_view(item))
    return views


def sum_rule_set_agreement_view(view: RuleSetAgreementView) -> float:
    parsed_created_at = int(view.created_at_text)
    parsed_amount = float(view.amount_text)
    return float(parsed_created_at) + parsed_amount


def rule_set_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.44
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def rule_set_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def probe_rule_set_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rule-set-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_expectation_checkpoints_for_agreement(items: list[ExpectationCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_rule_set_agreements_from_checkpoint(items: list[ExpectationCheckpoint]) -> list[RuleSetAgreement]:
    out: list[RuleSetAgreement] = []
    for item in items:
        derived = new_rule_set_agreement(item.code + "-next", item.label())
        out.append(derived)
    return out


def score_rule_set_agreement(item: RuleSetAgreement) -> str:
    return normalize_expectation_checkpoint_code(item.code)
