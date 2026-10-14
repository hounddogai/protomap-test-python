"""Rollback policies: the record, its validation rules, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.exception.training_run_plan import (
    TrainingRunPlan,
    classify_training_run_plan,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollbackPolicyStatus(StrEnum):
    """Where a rollback policy is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RollbackPolicy:
    """One rollback policy, with what the planners need to act on it."""

    code: str
    label: str
    region: str
    tags: list[str]
    external_ref: str
    quantity: int
    status: RollbackPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackPolicyStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RollbackPolicyStatus) -> bool:
        match self.status:
            case RollbackPolicyStatus.REQUESTED:
                return next_ == RollbackPolicyStatus.EXPIRED
            case RollbackPolicyStatus.GRANTED:
                return next_ == RollbackPolicyStatus.REVOKED or next_ == RollbackPolicyStatus.EXPIRED
            case RollbackPolicyStatus.REVOKED:
                return next_ == RollbackPolicyStatus.EXPIRED
        return False

    def move_to(self, next_: RollbackPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> RollbackPolicy:
        return RollbackPolicy(
            code=self.code,
            label=self.label,
            region=self.region,
            tags=self.tags,
            external_ref=self.external_ref,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_rollback_policy(code: str, label: str) -> RollbackPolicy:
    """Starts a rollback policy in status requested."""
    return RollbackPolicy(
        code=code,
        label=label,
        region="",
        tags=[],
        external_ref="",
        quantity=0,
        status=RollbackPolicyStatus.REQUESTED,
    )


class RollbackPolicyRule(Protocol):
    """A rule a rollback policy must pass. Check returns its problems, or none."""

    def check(self, item: RollbackPolicy) -> list[str]: ...


@dataclass
class RollbackPolicyRequiredRegionRule:
    message: str

    def check(self, item: RollbackPolicy) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackPolicyCodeLengthRule:
    max_length: int

    def check(self, item: RollbackPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackPolicyRegionLengthRule:
    max_length: int

    def check(self, item: RollbackPolicy) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackPolicyRequiredLabelRule:
    message: str

    def check(self, item: RollbackPolicy) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackPolicyCodePrefixRule:
    prefix: str

    def check(self, item: RollbackPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollbackPolicyValidator:
    """Runs every rule of a rollback policy."""

    rules: list[RollbackPolicyRule]

    def validate(self, item: RollbackPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollbackPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollbackPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rollback_policy_validator() -> RollbackPolicyValidator:
    return RollbackPolicyValidator(
        rules=[RollbackPolicyRequiredRegionRule(message="rollback policy needs this field"), RollbackPolicyCodeLengthRule(max_length=86400), RollbackPolicyRegionLengthRule(max_length=120), RollbackPolicyRequiredLabelRule(message="rollback policy needs a value"), RollbackPolicyCodePrefixRule(prefix="REF")],
    )


@dataclass
class RollbackPolicyReport:
    """Totals of rollback policies by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_rollback_policy_report(title: str, items: list[RollbackPolicy], clock: Clock) -> RollbackPolicyReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return RollbackPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rollback_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 51705.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 51705.0:
            break
        spent += amount
        accepted += 1
    return accepted


def rollback_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def summarize_training_run_plans_for_policy(items: list[TrainingRunPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_rollback_policies_from_plan(items: list[TrainingRunPlan]) -> list[RollbackPolicy]:
    out: list[RollbackPolicy] = []
    for item in items:
        derived = new_rollback_policy(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def reconcile_rollback_policy(item: RollbackPolicy) -> str:
    return classify_training_run_plan(item.measured_value())
