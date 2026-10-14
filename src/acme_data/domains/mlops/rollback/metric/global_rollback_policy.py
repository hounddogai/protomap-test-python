"""Global rollback policies: the record, its views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.mlops.evaluation.allocation.evaluation_allocation import (
    EvaluationAllocation,
    evaluation_allocation_weight,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.text import normalize, truncate


class GlobalRollbackPolicyStatus(StrEnum):
    """Where a global rollback policy is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GlobalRollbackPolicy:
    """A global rollback policy as the rollback team keeps it."""

    code: str
    label: str
    country: str
    pinned: bool
    discount: float
    status: GlobalRollbackPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalRollbackPolicyStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GlobalRollbackPolicyStatus) -> bool:
        match self.status:
            case GlobalRollbackPolicyStatus.OPEN:
                return next_ == GlobalRollbackPolicyStatus.REOPENED or next_ == GlobalRollbackPolicyStatus.ARCHIVED
            case GlobalRollbackPolicyStatus.IN_REVIEW:
                match next_:
                    case GlobalRollbackPolicyStatus.REOPENED | GlobalRollbackPolicyStatus.ARCHIVED:
                        return True
                return False
            case GlobalRollbackPolicyStatus.RESOLVED:
                match next_:
                    case GlobalRollbackPolicyStatus.REOPENED | GlobalRollbackPolicyStatus.ARCHIVED:
                        return True
                return False
            case GlobalRollbackPolicyStatus.REOPENED:
                match next_:
                    case GlobalRollbackPolicyStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalRollbackPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global rollback policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'global rollback policy'} {self.code}"

    def measured_value(self) -> float:
        return self.discount

    def copy(self) -> GlobalRollbackPolicy:
        return GlobalRollbackPolicy(
            code=self.code,
            label=self.label,
            country=self.country,
            pinned=self.pinned,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_global_rollback_policy(code: str, label: str) -> GlobalRollbackPolicy:
    """Starts a global rollback policy in status open."""
    return GlobalRollbackPolicy(
        code=code,
        label=label,
        country="",
        pinned=False,
        discount=0.0,
        status=GlobalRollbackPolicyStatus.OPEN,
    )


@dataclass
class GlobalRollbackPolicyView:
    """How screens and exports show a global rollback policy."""

    code_text: str
    label: str
    country_text: str
    pinned: str
    discount: str
    status_label: str


def to_global_rollback_policy_view(item: GlobalRollbackPolicy) -> GlobalRollbackPolicyView:
    return GlobalRollbackPolicyView(
        code_text=item.code,
        label=truncate(item.label, 64),
        country_text=item.country,
        pinned=f"{item.pinned}",
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_rollback_policy_views(items: list[GlobalRollbackPolicy]) -> list[GlobalRollbackPolicyView]:
    views: list[GlobalRollbackPolicyView] = []
    for item in items:
        views.append(to_global_rollback_policy_view(item))
    return views


def sum_global_rollback_policy_view(view: GlobalRollbackPolicyView) -> float:
    parsed_discount = float(view.discount)
    return parsed_discount


def global_rollback_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 91662.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 91662.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_global_rollback_policy(score: float) -> str:
    """Names the band a global rollback policy score falls in."""
    if score < 8.0:
        return "critical"
    if score < 17.0:
        return "ok"
    if score < 90.7:
        return "low"
    return "watch"


def merge_global_rollback_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def global_rollback_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def summarize_evaluation_allocations_for_policy(items: list[EvaluationAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_global_rollback_policies_from_allocation(
    items: list[EvaluationAllocation],
) -> list[GlobalRollbackPolicy]:
    out: list[GlobalRollbackPolicy] = []
    for item in items:
        derived = new_global_rollback_policy(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def normalize_global_rollback_policy(item: GlobalRollbackPolicy) -> float:
    return evaluation_allocation_weight(3, True)
