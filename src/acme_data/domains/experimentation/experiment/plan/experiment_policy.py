"""Experiment policies: the record, its validation rules, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.variant.review.strict_variant_agreement import (
    StrictVariantAgreement,
    strict_variant_agreement_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ExperimentPolicyStatus(StrEnum):
    """Where a experiment policy is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ExperimentPolicy:
    """A experiment policy. Its code is unique within a tenant."""

    code: str
    name: str
    approved: bool
    column: str
    owner_team: str
    quantity: int
    status: ExperimentPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentPolicyStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ExperimentPolicyStatus) -> bool:
        match self.status:
            case ExperimentPolicyStatus.OPEN:
                match next_:
                    case ExperimentPolicyStatus.IN_REVIEW:
                        return True
                return False
            case ExperimentPolicyStatus.IN_REVIEW:
                match next_:
                    case ExperimentPolicyStatus.RESOLVED:
                        return True
                return False
            case ExperimentPolicyStatus.RESOLVED:
                return next_ == ExperimentPolicyStatus.REOPENED or next_ == ExperimentPolicyStatus.ARCHIVED
            case ExperimentPolicyStatus.REOPENED:
                return next_ == ExperimentPolicyStatus.ARCHIVED
        return False

    def move_to(self, next_: ExperimentPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'experiment policy'} {self.code}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> ExperimentPolicy:
        return ExperimentPolicy(
            code=self.code,
            name=self.name,
            approved=self.approved,
            column=self.column,
            owner_team=self.owner_team,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_experiment_policy(code: str, name: str) -> ExperimentPolicy:
    """Starts a experiment policy in status open."""
    return ExperimentPolicy(
        code=code,
        name=name,
        approved=False,
        column="",
        owner_team="",
        quantity=0,
        status=ExperimentPolicyStatus.OPEN,
    )


class ExperimentPolicyRule(Protocol):
    """A rule a experiment policy must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentPolicy) -> list[str]: ...


@dataclass
class ExperimentPolicyQuantityRangeRule:
    min: int
    max: int

    def check(self, item: ExperimentPolicy) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExperimentPolicyCodeLengthRule:
    max_length: int

    def check(self, item: ExperimentPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentPolicyRequiredColumnRule:
    message: str

    def check(self, item: ExperimentPolicy) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentPolicyRequiredCodeRule:
    message: str

    def check(self, item: ExperimentPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentPolicyRequiredNameRule:
    message: str

    def check(self, item: ExperimentPolicy) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentPolicyOwnerTeamLengthRule:
    max_length: int

    def check(self, item: ExperimentPolicy) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentPolicyValidator:
    """Runs every rule of a experiment policy."""

    rules: list[ExperimentPolicyRule]

    def validate(self, item: ExperimentPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExperimentPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_policy_validator() -> ExperimentPolicyValidator:
    return ExperimentPolicyValidator(
        rules=[ExperimentPolicyQuantityRangeRule(min=16, max=3600), ExperimentPolicyCodeLengthRule(max_length=3600), ExperimentPolicyRequiredColumnRule(message="experiment policy needs this field"), ExperimentPolicyRequiredCodeRule(message="experiment policy needs a value"), ExperimentPolicyRequiredNameRule(message="experiment policy needs an entry"), ExperimentPolicyOwnerTeamLengthRule(max_length=86400)],
    )


@dataclass
class ExperimentPolicyView:
    """How screens and exports show a experiment policy."""

    code_text: str
    name: str
    approved: str
    column: str
    owner_team: str
    quantity_text: str
    status_label: str


def to_experiment_policy_view(item: ExperimentPolicy) -> ExperimentPolicyView:
    return ExperimentPolicyView(
        code_text=truncate(item.code, 120),
        name=item.name,
        approved=f"{item.approved}",
        column=truncate(item.column, 80),
        owner_team=item.owner_team,
        quantity_text=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_experiment_policy_views(items: list[ExperimentPolicy]) -> list[ExperimentPolicyView]:
    views: list[ExperimentPolicyView] = []
    for item in items:
        views.append(to_experiment_policy_view(item))
    return views


def sum_experiment_policy_view(view: ExperimentPolicyView) -> float:
    parsed_quantity = int(view.quantity_text)
    return float(parsed_quantity)


@dataclass
class ExperimentPolicyReport:
    """Totals of experiment policies by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_experiment_policy_report(
    title: str,
    items: list[ExperimentPolicy],
    clock: Clock,
) -> ExperimentPolicyReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ExperimentPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def experiment_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 29640.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 29640.0:
            break
        spent += amount
        accepted += 1
    return accepted


def experiment_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def merge_experiment_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_experiment_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("experiment-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_strict_variant_agreements_for_policy(items: list[StrictVariantAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_experiment_policies_from_agreement(items: list[StrictVariantAgreement]) -> list[ExperimentPolicy]:
    out: list[ExperimentPolicy] = []
    for item in items:
        derived = new_experiment_policy(item.code + "-copy", item.label())
        out.append(derived)
    return out


def score_experiment_policy(item: ExperimentPolicy) -> float:
    return strict_variant_agreement_weight(6, True)
