"""Legacy partition plan rules: the record, its reports, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.streaming.partition_plan.digest.batched_partition_plan_slot import (
    classify_batched_partition_plan_slot,
)
from acme_data.domains.streaming.partition_plan.digest.default_partition_plan_draft import DefaultPartitionPlanDraft
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyPartitionPlanRuleStatus(StrEnum):
    """Where a legacy partition plan rule is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LegacyPartitionPlanRule:
    """A legacy partition plan rule. Its code is unique within a tenant."""

    code: str
    title: str
    amount: float
    row_count: int
    job_id: str
    maximum: float
    model_id: str
    description: str
    batch_size: int
    category: str
    status: LegacyPartitionPlanRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyPartitionPlanRuleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LegacyPartitionPlanRuleStatus) -> bool:
        match self.status:
            case LegacyPartitionPlanRuleStatus.PLANNED:
                return next_ == LegacyPartitionPlanRuleStatus.SCHEDULED or next_ == LegacyPartitionPlanRuleStatus.COMPLETED
            case LegacyPartitionPlanRuleStatus.SCHEDULED:
                return next_ == LegacyPartitionPlanRuleStatus.COMPLETED or next_ == LegacyPartitionPlanRuleStatus.CANCELLED
            case LegacyPartitionPlanRuleStatus.IN_PROGRESS:
                match next_:
                    case LegacyPartitionPlanRuleStatus.COMPLETED | LegacyPartitionPlanRuleStatus.CANCELLED:
                        return True
                return False
            case LegacyPartitionPlanRuleStatus.COMPLETED:
                return next_ == LegacyPartitionPlanRuleStatus.CANCELLED
        return False

    def move_to(self, next_: LegacyPartitionPlanRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy partition plan rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_value(self) -> float:
        return round(float(self.batch_size) * self.maximum, 2)

    def copy(self) -> LegacyPartitionPlanRule:
        return LegacyPartitionPlanRule(
            code=self.code,
            title=self.title,
            amount=self.amount,
            row_count=self.row_count,
            job_id=self.job_id,
            maximum=self.maximum,
            model_id=self.model_id,
            description=self.description,
            batch_size=self.batch_size,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_legacy_partition_plan_rule(code: str, title: str) -> LegacyPartitionPlanRule:
    """Starts a legacy partition plan rule in status planned."""
    return LegacyPartitionPlanRule(
        code=code,
        title=title,
        amount=0.0,
        row_count=0,
        job_id="",
        maximum=0.0,
        model_id="",
        description="",
        batch_size=0,
        category="",
        status=LegacyPartitionPlanRuleStatus.PLANNED,
    )


@dataclass
class LegacyPartitionPlanRuleReport:
    """Totals of legacy partition plan rules by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_legacy_partition_plan_rule_report(
    title: str,
    items: list[LegacyPartitionPlanRule],
    clock: Clock,
) -> LegacyPartitionPlanRuleReport:
    groups: dict[str, list[LegacyPartitionPlanRule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyPartitionPlanRule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return LegacyPartitionPlanRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_legacy_partition_plan_rule_code(code: str) -> str:
    """Puts a legacy partition plan rule code in its canonical LPPR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LPPR-"):
        return clean
    return f"LPPR-{clean.replace(' ', '-')}"


def legacy_partition_plan_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.87
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_default_partition_plan_drafts_for_rule(items: list[DefaultPartitionPlanDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_legacy_partition_plan_rules_from_draft(
    items: list[DefaultPartitionPlanDraft],
) -> list[LegacyPartitionPlanRule]:
    out: list[LegacyPartitionPlanRule] = []
    for item in items:
        derived = new_legacy_partition_plan_rule(item.code + "-plan", item.label())
        out.append(derived)
    return out


def rank_legacy_partition_plan_rule(item: LegacyPartitionPlanRule) -> str:
    return classify_batched_partition_plan_slot(item.adjusted_value())
