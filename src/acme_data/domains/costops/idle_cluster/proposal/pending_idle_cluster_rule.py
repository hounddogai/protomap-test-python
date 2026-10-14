"""Pending idle cluster rules: the record, its calculation, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.capped_cluster_window.regional_idle_cluster_summary import (
    normalize_regional_idle_cluster_summary_code,
)
from acme_data.domains.costops.idle_cluster.capped_cluster_window.weighted_idle_cluster_mapping import (
    WeightedIdleClusterMapping,
)
from acme_data.domains.costops.query_cost.manifests.strict_query_cost_checkpoint import (
    strict_query_cost_checkpoint_weight,
)
from acme_data.domains.costops.query_cost.manifests.tiered_query_cost_batch import TieredQueryCostBatch
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingIdleClusterRuleStatus(StrEnum):
    """Where a pending idle cluster rule is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingIdleClusterRule:
    """One pending idle cluster rule, with what the planners need to act on it."""

    code: str
    title: str
    quantity: int
    owner_team: str
    attempts: int
    label: str
    cost: float
    pinned: bool
    checksum: str
    sequence: int
    status: PendingIdleClusterRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingIdleClusterRuleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingIdleClusterRuleStatus) -> bool:
        match self.status:
            case PendingIdleClusterRuleStatus.PLANNED:
                return next_ == PendingIdleClusterRuleStatus.IN_PROGRESS
            case PendingIdleClusterRuleStatus.SCHEDULED:
                return next_ == PendingIdleClusterRuleStatus.IN_PROGRESS or next_ == PendingIdleClusterRuleStatus.COMPLETED
            case PendingIdleClusterRuleStatus.IN_PROGRESS:
                return next_ == PendingIdleClusterRuleStatus.COMPLETED or next_ == PendingIdleClusterRuleStatus.CANCELLED
            case PendingIdleClusterRuleStatus.COMPLETED:
                return next_ == PendingIdleClusterRuleStatus.CANCELLED
        return False

    def move_to(self, next_: PendingIdleClusterRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending idle cluster rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_total(self) -> float:
        return round(float(self.attempts) + float(self.sequence), 2)

    def copy(self) -> PendingIdleClusterRule:
        return PendingIdleClusterRule(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            owner_team=self.owner_team,
            attempts=self.attempts,
            label=self.label,
            cost=self.cost,
            pinned=self.pinned,
            checksum=self.checksum,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_pending_idle_cluster_rule(code: str, title: str) -> PendingIdleClusterRule:
    """Starts a pending idle cluster rule in status planned."""
    return PendingIdleClusterRule(
        code=code,
        title=title,
        quantity=0,
        owner_team="",
        attempts=0,
        label="",
        cost=0.0,
        pinned=False,
        checksum="",
        sequence=0,
        status=PendingIdleClusterRuleStatus.PLANNED,
    )


class PendingIdleClusterRuleAdjuster(Protocol):
    """One step of the pending idle cluster rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingIdleClusterRule, value: float) -> float: ...


@dataclass
class PercentPendingIdleClusterRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingIdleClusterRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPendingIdleClusterRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingIdleClusterRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class OwnerTeamPendingIdleClusterRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: PendingIdleClusterRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingPendingIdleClusterRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingIdleClusterRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedPendingIdleClusterRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingIdleClusterRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingIdleClusterRuleEngine:
    """Runs the pending idle cluster rule steps in order and keeps a trace of each."""

    steps: list[PendingIdleClusterRuleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingIdleClusterRule) -> float:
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

    def evaluate_all(self, items: list[PendingIdleClusterRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_idle_cluster_rule_engine(flags: Registry) -> PendingIdleClusterRuleEngine:
    return PendingIdleClusterRuleEngine(
        steps=[PercentPendingIdleClusterRuleAdjuster(percent=-18.2), TieredPendingIdleClusterRuleAdjuster(bounds=[3601.0, 4004.0, 4728.0, 9549.0], rates=[1.19, 0.85, 0.92, 0.86]), OwnerTeamPendingIdleClusterRuleAdjuster(factors={"east": 1.39}), RoundingPendingIdleClusterRuleAdjuster(step=0.5), FlaggedPendingIdleClusterRuleAdjuster(flags=flags, flag="pending-idle-cluster-rule-scheduled", percent=0.1)],
        trace=[],
        floor=2.6,
        ceiling=32439.8,
    )


@dataclass
class PendingIdleClusterRuleView:
    """How screens and exports show a pending idle cluster rule."""

    code: str
    title_text: str
    quantity_text: str
    owner_team: str
    attempts: str
    label: str
    cost_text: str
    pinned: str
    checksum_text: str
    sequence: str
    status_label: str


def to_pending_idle_cluster_rule_view(item: PendingIdleClusterRule) -> PendingIdleClusterRuleView:
    return PendingIdleClusterRuleView(
        code=item.code,
        title_text=item.title,
        quantity_text=str(item.quantity),
        owner_team=item.owner_team,
        attempts=str(item.attempts),
        label=truncate(item.label, 120),
        cost_text=format(item.cost, ".2f"),
        pinned=f"{item.pinned}",
        checksum_text=item.checksum,
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_pending_idle_cluster_rule_views(items: list[PendingIdleClusterRule]) -> list[PendingIdleClusterRuleView]:
    views: list[PendingIdleClusterRuleView] = []
    for item in items:
        views.append(to_pending_idle_cluster_rule_view(item))
    return views


def sum_pending_idle_cluster_rule_view(view: PendingIdleClusterRuleView) -> float:
    parsed_quantity = int(view.quantity_text)
    parsed_attempts = int(view.attempts)
    parsed_cost = float(view.cost_text)
    return float(parsed_quantity) + float(parsed_attempts) + parsed_cost


@dataclass
class PendingIdleClusterRuleReport:
    """Totals of pending idle cluster rules by owner team."""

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


def build_pending_idle_cluster_rule_report(
    title: str,
    items: list[PendingIdleClusterRule],
    clock: Clock,
) -> PendingIdleClusterRuleReport:
    groups: dict[str, list[PendingIdleClusterRule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingIdleClusterRule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return PendingIdleClusterRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def pending_idle_cluster_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 557.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 557.0:
            break
        spent += amount
        accepted += 1
    return accepted


def pending_idle_cluster_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.27
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_tiered_query_cost_batches_for_rule(items: list[TieredQueryCostBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_pending_idle_cluster_rules_from_batch(items: list[TieredQueryCostBatch]) -> list[PendingIdleClusterRule]:
    out: list[PendingIdleClusterRule] = []
    for item in items:
        derived = new_pending_idle_cluster_rule(item.code + "-draft", item.label())
        out.append(derived)
    return out


def derive_pending_idle_cluster_rule(item: PendingIdleClusterRule) -> float:
    return strict_query_cost_checkpoint_weight(5, True)


def summarize_weighted_idle_cluster_mappings_for_rule(items: list[WeightedIdleClusterMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_pending_idle_cluster_rules_from_mapping(
    items: list[WeightedIdleClusterMapping],
) -> list[PendingIdleClusterRule]:
    out: list[PendingIdleClusterRule] = []
    for item in items:
        derived = new_pending_idle_cluster_rule(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def normalize_pending_idle_cluster_rule(item: PendingIdleClusterRule) -> str:
    return normalize_regional_idle_cluster_summary_code(item.code)
