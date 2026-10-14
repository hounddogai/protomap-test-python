"""Adaptive audit budgets: the record, its validation rules, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.draft.global_purpose_audit import global_purpose_audit_bucket
from acme_data.domains.governance.purpose.draft.primary_purpose_draft import PrimaryPurposeDraft
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveAuditBudgetStatus(StrEnum):
    """Where a adaptive audit budget is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AdaptiveAuditBudget:
    """The record of a adaptive audit budget and its current status."""

    code: str
    title: str
    feature_name: str
    segment: str
    ratio: float
    category: str
    created_at: int
    description: str
    dataset_id: str
    minimum: float
    status: AdaptiveAuditBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveAuditBudgetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AdaptiveAuditBudgetStatus) -> bool:
        match self.status:
            case AdaptiveAuditBudgetStatus.PROPOSED:
                match next_:
                    case AdaptiveAuditBudgetStatus.WITHDRAWN:
                        return True
                return False
            case AdaptiveAuditBudgetStatus.APPROVED:
                return next_ == AdaptiveAuditBudgetStatus.WITHDRAWN
            case AdaptiveAuditBudgetStatus.REJECTED:
                return next_ == AdaptiveAuditBudgetStatus.WITHDRAWN
        return False

    def move_to(self, next_: AdaptiveAuditBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive audit budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_total(self) -> float:
        return round(self.minimum + self.ratio, 2)

    def copy(self) -> AdaptiveAuditBudget:
        return AdaptiveAuditBudget(
            code=self.code,
            title=self.title,
            feature_name=self.feature_name,
            segment=self.segment,
            ratio=self.ratio,
            category=self.category,
            created_at=self.created_at,
            description=self.description,
            dataset_id=self.dataset_id,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_adaptive_audit_budget(code: str, title: str) -> AdaptiveAuditBudget:
    """Starts a adaptive audit budget in status proposed."""
    return AdaptiveAuditBudget(
        code=code,
        title=title,
        feature_name="",
        segment="",
        ratio=0.0,
        category="",
        created_at=0,
        description="",
        dataset_id="",
        minimum=0.0,
        status=AdaptiveAuditBudgetStatus.PROPOSED,
    )


class AdaptiveAuditBudgetRule(Protocol):
    """A rule a adaptive audit budget must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveAuditBudget) -> list[str]: ...


@dataclass
class AdaptiveAuditBudgetRequiredFeatureNameRule:
    message: str

    def check(self, item: AdaptiveAuditBudget) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveAuditBudgetRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveAuditBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveAuditBudgetRatioRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveAuditBudget) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveAuditBudgetTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveAuditBudget) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveAuditBudgetFeatureNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveAuditBudget) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveAuditBudgetRequiredSegmentRule:
    message: str

    def check(self, item: AdaptiveAuditBudget) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveAuditBudgetValidator:
    """Runs every rule of a adaptive audit budget."""

    rules: list[AdaptiveAuditBudgetRule]

    def validate(self, item: AdaptiveAuditBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveAuditBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveAuditBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_audit_budget_validator() -> AdaptiveAuditBudgetValidator:
    return AdaptiveAuditBudgetValidator(
        rules=[AdaptiveAuditBudgetRequiredFeatureNameRule(message="adaptive audit budget needs an entry"), AdaptiveAuditBudgetRequiredCodeRule(message="adaptive audit budget needs this field"), AdaptiveAuditBudgetRatioRangeRule(min=3.8, max=3248.4), AdaptiveAuditBudgetTitleLengthRule(max_length=16), AdaptiveAuditBudgetFeatureNameLengthRule(max_length=255), AdaptiveAuditBudgetRequiredSegmentRule(message="adaptive audit budget needs a value")],
    )


@dataclass
class AdaptiveAuditBudgetReport:
    """Totals of adaptive audit budgets by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_adaptive_audit_budget_report(
    title: str,
    items: list[AdaptiveAuditBudget],
    clock: Clock,
) -> AdaptiveAuditBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveAuditBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def adaptive_audit_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def probe_adaptive_audit_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-audit-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_adaptive_audit_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_adaptive_audit_budget_code(code: str) -> str:
    """Puts a adaptive audit budget code in its canonical AAB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AAB-"):
        return clean
    return f"AAB-{clean.replace(' ', '-')}"


def summarize_primary_purpose_drafts_for_budget(items: list[PrimaryPurposeDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_adaptive_audit_budgets_from_draft(items: list[PrimaryPurposeDraft]) -> list[AdaptiveAuditBudget]:
    out: list[AdaptiveAuditBudget] = []
    for item in items:
        derived = new_adaptive_audit_budget(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def summarize_adaptive_audit_budget(item: AdaptiveAuditBudget) -> str:
    return global_purpose_audit_bucket(item.weighted_total())
