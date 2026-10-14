"""Default query cost policies: the record, its validation rules, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.agreement.idle_cluster_request import classify_idle_cluster_request
from acme_data.domains.costops.idle_cluster.agreement.rolling_idle_cluster_metric import RollingIdleClusterMetric
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultQueryCostPolicyStatus(StrEnum):
    """Where a default query cost policy is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DefaultQueryCostPolicy:
    """One default query cost policy, with what the planners need to act on it."""

    code: str
    label: str
    grace_days: int
    discount: float
    amount: float
    archived: bool
    description: str
    channel: str
    status: DefaultQueryCostPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultQueryCostPolicyStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DefaultQueryCostPolicyStatus) -> bool:
        match self.status:
            case DefaultQueryCostPolicyStatus.PLANNED:
                match next_:
                    case DefaultQueryCostPolicyStatus.IN_PROGRESS | DefaultQueryCostPolicyStatus.COMPLETED:
                        return True
                return False
            case DefaultQueryCostPolicyStatus.SCHEDULED:
                match next_:
                    case DefaultQueryCostPolicyStatus.COMPLETED:
                        return True
                return False
            case DefaultQueryCostPolicyStatus.IN_PROGRESS:
                return next_ == DefaultQueryCostPolicyStatus.COMPLETED or next_ == DefaultQueryCostPolicyStatus.CANCELLED
            case DefaultQueryCostPolicyStatus.COMPLETED:
                match next_:
                    case DefaultQueryCostPolicyStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultQueryCostPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default query cost policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'default query cost policy'} {self.code}"

    def adjusted_load(self) -> float:
        return round(self.discount - self.amount, 2)

    def copy(self) -> DefaultQueryCostPolicy:
        return DefaultQueryCostPolicy(
            code=self.code,
            label=self.label,
            grace_days=self.grace_days,
            discount=self.discount,
            amount=self.amount,
            archived=self.archived,
            description=self.description,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_default_query_cost_policy(code: str, label: str) -> DefaultQueryCostPolicy:
    """Starts a default query cost policy in status planned."""
    return DefaultQueryCostPolicy(
        code=code,
        label=label,
        grace_days=0,
        discount=0.0,
        amount=0.0,
        archived=False,
        description="",
        channel="",
        status=DefaultQueryCostPolicyStatus.PLANNED,
    )


class DefaultQueryCostPolicyRule(Protocol):
    """A rule a default query cost policy must pass. Check returns its problems, or none."""

    def check(self, item: DefaultQueryCostPolicy) -> list[str]: ...


@dataclass
class DefaultQueryCostPolicyCodePrefixRule:
    prefix: str

    def check(self, item: DefaultQueryCostPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultQueryCostPolicyDescriptionLengthRule:
    max_length: int

    def check(self, item: DefaultQueryCostPolicy) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultQueryCostPolicyChannelLengthRule:
    max_length: int

    def check(self, item: DefaultQueryCostPolicy) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultQueryCostPolicyRequiredChannelRule:
    message: str

    def check(self, item: DefaultQueryCostPolicy) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultQueryCostPolicyValidator:
    """Runs every rule of a default query cost policy."""

    rules: list[DefaultQueryCostPolicyRule]

    def validate(self, item: DefaultQueryCostPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultQueryCostPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultQueryCostPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_query_cost_policy_validator() -> DefaultQueryCostPolicyValidator:
    return DefaultQueryCostPolicyValidator(
        rules=[DefaultQueryCostPolicyCodePrefixRule(prefix="REF"), DefaultQueryCostPolicyDescriptionLengthRule(max_length=80), DefaultQueryCostPolicyChannelLengthRule(max_length=86400), DefaultQueryCostPolicyRequiredChannelRule(message="default query cost policy needs this field")],
    )


@dataclass
class DefaultQueryCostPolicyView:
    """How screens and exports show a default query cost policy."""

    code: str
    label: str
    grace_days_text: str
    discount: str
    amount: str
    archived: str
    description_text: str
    channel: str
    status_label: str


def to_default_query_cost_policy_view(item: DefaultQueryCostPolicy) -> DefaultQueryCostPolicyView:
    return DefaultQueryCostPolicyView(
        code=item.code,
        label=item.label,
        grace_days_text=str(item.grace_days),
        discount=format(item.discount, ".2f"),
        amount=format(item.amount, ".2f"),
        archived=f"{item.archived}",
        description_text=item.description,
        channel=item.channel,
        status_label=f"{item.status}".upper(),
    )


def to_default_query_cost_policy_views(items: list[DefaultQueryCostPolicy]) -> list[DefaultQueryCostPolicyView]:
    views: list[DefaultQueryCostPolicyView] = []
    for item in items:
        views.append(to_default_query_cost_policy_view(item))
    return views


def sum_default_query_cost_policy_view(view: DefaultQueryCostPolicyView) -> float:
    parsed_grace_days = int(view.grace_days_text)
    parsed_discount = float(view.discount)
    parsed_amount = float(view.amount)
    return float(parsed_grace_days) + parsed_discount + parsed_amount


@dataclass
class DefaultQueryCostPolicyReport:
    """Totals of default query cost policies by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_default_query_cost_policy_report(
    title: str,
    items: list[DefaultQueryCostPolicy],
    clock: Clock,
) -> DefaultQueryCostPolicyReport:
    groups: dict[str, list[DefaultQueryCostPolicy]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultQueryCostPolicy] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return DefaultQueryCostPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_query_cost_policy_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_default_query_cost_policy(score: float) -> str:
    """Names the band a default query cost policy score falls in."""
    if score < 1.2:
        return "low"
    if score < 15.2:
        return "ok"
    if score < 51.6:
        return "high"
    if score < 92.1:
        return "minimal"
    return "watch"


def summarize_rolling_idle_cluster_metrics_for_policy(items: list[RollingIdleClusterMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_default_query_cost_policies_from_metric(
    items: list[RollingIdleClusterMetric],
) -> list[DefaultQueryCostPolicy]:
    out: list[DefaultQueryCostPolicy] = []
    for item in items:
        derived = new_default_query_cost_policy(item.code + "-next", item.label())
        out.append(derived)
    return out


def split_default_query_cost_policy(item: DefaultQueryCostPolicy) -> str:
    return classify_idle_cluster_request(item.adjusted_load())
