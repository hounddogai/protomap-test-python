"""Tiered query plan policies: the record, its validation rules, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.plan_checkpoint.scheduled_query_plan_checkpoint import (
    ScheduledQueryPlanCheckpoint,
)
from acme_data.domains.semantic.query_plan.plan_checkpoint.scheduled_query_plan_claim import (
    scheduled_query_plan_claim_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredQueryPlanPolicyStatus(StrEnum):
    """Where a tiered query plan policy is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TieredQueryPlanPolicy:
    """One tiered query plan policy, with what the planners need to act on it."""

    code: str
    title: str
    freshness_hours: int
    floor_value: float
    visible: bool
    capacity: int
    limit: int
    score: float
    region: str
    status: TieredQueryPlanPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredQueryPlanPolicyStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TieredQueryPlanPolicyStatus) -> bool:
        match self.status:
            case TieredQueryPlanPolicyStatus.REQUESTED:
                return next_ == TieredQueryPlanPolicyStatus.GRANTED or next_ == TieredQueryPlanPolicyStatus.EXPIRED
            case TieredQueryPlanPolicyStatus.GRANTED:
                match next_:
                    case TieredQueryPlanPolicyStatus.EXPIRED:
                        return True
                return False
            case TieredQueryPlanPolicyStatus.REVOKED:
                return next_ == TieredQueryPlanPolicyStatus.EXPIRED
        return False

    def move_to(self, next_: TieredQueryPlanPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered query plan policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_load(self) -> float:
        return round(self.floor_value * float(self.capacity), 2)

    def copy(self) -> TieredQueryPlanPolicy:
        return TieredQueryPlanPolicy(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            floor_value=self.floor_value,
            visible=self.visible,
            capacity=self.capacity,
            limit=self.limit,
            score=self.score,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_tiered_query_plan_policy(code: str, title: str) -> TieredQueryPlanPolicy:
    """Starts a tiered query plan policy in status requested."""
    return TieredQueryPlanPolicy(
        code=code,
        title=title,
        freshness_hours=0,
        floor_value=0.0,
        visible=False,
        capacity=0,
        limit=0,
        score=0.0,
        region="",
        status=TieredQueryPlanPolicyStatus.REQUESTED,
    )


class TieredQueryPlanPolicyRule(Protocol):
    """A rule a tiered query plan policy must pass. Check returns its problems, or none."""

    def check(self, item: TieredQueryPlanPolicy) -> list[str]: ...


@dataclass
class TieredQueryPlanPolicyFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: TieredQueryPlanPolicy) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredQueryPlanPolicyLimitRangeRule:
    min: int
    max: int

    def check(self, item: TieredQueryPlanPolicy) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class TieredQueryPlanPolicyCapacityRangeRule:
    min: int
    max: int

    def check(self, item: TieredQueryPlanPolicy) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredQueryPlanPolicyTitleLengthRule:
    max_length: int

    def check(self, item: TieredQueryPlanPolicy) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredQueryPlanPolicyRequiredRegionRule:
    message: str

    def check(self, item: TieredQueryPlanPolicy) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredQueryPlanPolicyValidator:
    """Runs every rule of a tiered query plan policy."""

    rules: list[TieredQueryPlanPolicyRule]

    def validate(self, item: TieredQueryPlanPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredQueryPlanPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredQueryPlanPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_query_plan_policy_validator() -> TieredQueryPlanPolicyValidator:
    return TieredQueryPlanPolicyValidator(
        rules=[TieredQueryPlanPolicyFreshnessHoursRangeRule(min=120, max=1000), TieredQueryPlanPolicyLimitRangeRule(min=80, max=255), TieredQueryPlanPolicyCapacityRangeRule(min=32, max=32), TieredQueryPlanPolicyTitleLengthRule(max_length=80), TieredQueryPlanPolicyRequiredRegionRule(message="tiered query plan policy needs a value")],
    )


@dataclass
class TieredQueryPlanPolicyView:
    """How screens and exports show a tiered query plan policy."""

    code_text: str
    title: str
    freshness_hours_text: str
    floor_value: str
    visible_text: str
    capacity: str
    limit: str
    score: str
    region: str
    status_label: str


def to_tiered_query_plan_policy_view(item: TieredQueryPlanPolicy) -> TieredQueryPlanPolicyView:
    return TieredQueryPlanPolicyView(
        code_text=item.code,
        title=item.title,
        freshness_hours_text=str(item.freshness_hours),
        floor_value=format(item.floor_value, ".2f"),
        visible_text=f"{item.visible}",
        capacity=str(item.capacity),
        limit=str(item.limit),
        score=format(item.score, ".2f"),
        region=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_query_plan_policy_views(items: list[TieredQueryPlanPolicy]) -> list[TieredQueryPlanPolicyView]:
    views: list[TieredQueryPlanPolicyView] = []
    for item in items:
        views.append(to_tiered_query_plan_policy_view(item))
    return views


def sum_tiered_query_plan_policy_view(view: TieredQueryPlanPolicyView) -> float:
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_floor_value = float(view.floor_value)
    parsed_capacity = int(view.capacity)
    return float(parsed_freshness_hours) + parsed_floor_value + float(parsed_capacity)


@dataclass
class TieredQueryPlanPolicyReport:
    """Totals of tiered query plan policies by region."""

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


def build_tiered_query_plan_policy_report(
    title: str,
    items: list[TieredQueryPlanPolicy],
    clock: Clock,
) -> TieredQueryPlanPolicyReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return TieredQueryPlanPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tiered_query_plan_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def tiered_query_plan_policy_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def tiered_query_plan_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_scheduled_query_plan_checkpoints_for_policy(
    items: list[ScheduledQueryPlanCheckpoint],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_tiered_query_plan_policies_from_checkpoint(
    items: list[ScheduledQueryPlanCheckpoint],
) -> list[TieredQueryPlanPolicy]:
    out: list[TieredQueryPlanPolicy] = []
    for item in items:
        derived = new_tiered_query_plan_policy(item.code + "-copy", item.label())
        out.append(derived)
    return out


def apply_tiered_query_plan_policy(item: TieredQueryPlanPolicy) -> str:
    return scheduled_query_plan_claim_bucket(item.adjusted_load())
