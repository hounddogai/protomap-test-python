"""Adaptive deployment tiers: the record, its validation rules, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.view_draft.primary_feature_view_policy import PrimaryFeatureViewPolicy
from acme_data.domains.mlops.feature_view.view_draft.scheduled_feature_view_draft import (
    normalize_scheduled_feature_view_draft_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveDeploymentTierStatus(StrEnum):
    """Where a adaptive deployment tier is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AdaptiveDeploymentTier:
    """The record of a adaptive deployment tier and its current status."""

    code: str
    label: str
    owner_team: str
    approved: bool
    name: str
    cost: float
    job_id: str
    budget: float
    tags: list[str]
    currency: str
    sample_rate: float
    status: AdaptiveDeploymentTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveDeploymentTierStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveDeploymentTierStatus) -> bool:
        match self.status:
            case AdaptiveDeploymentTierStatus.CREATED:
                match next_:
                    case AdaptiveDeploymentTierStatus.RETIRED:
                        return True
                return False
            case AdaptiveDeploymentTierStatus.VALIDATED:
                return next_ == AdaptiveDeploymentTierStatus.PUBLISHED or next_ == AdaptiveDeploymentTierStatus.RETIRED
            case AdaptiveDeploymentTierStatus.PUBLISHED:
                match next_:
                    case AdaptiveDeploymentTierStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveDeploymentTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive deployment tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'adaptive deployment tier'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_load(self) -> float:
        return round(self.budget * self.sample_rate, 2)

    def copy(self) -> AdaptiveDeploymentTier:
        return AdaptiveDeploymentTier(
            code=self.code,
            label=self.label,
            owner_team=self.owner_team,
            approved=self.approved,
            name=self.name,
            cost=self.cost,
            job_id=self.job_id,
            budget=self.budget,
            tags=self.tags,
            currency=self.currency,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_adaptive_deployment_tier(code: str, label: str) -> AdaptiveDeploymentTier:
    """Starts a adaptive deployment tier in status created."""
    return AdaptiveDeploymentTier(
        code=code,
        label=label,
        owner_team="",
        approved=False,
        name="",
        cost=0.0,
        job_id="",
        budget=0.0,
        tags=[],
        currency="",
        sample_rate=0.0,
        status=AdaptiveDeploymentTierStatus.CREATED,
    )


class AdaptiveDeploymentTierRule(Protocol):
    """A rule a adaptive deployment tier must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveDeploymentTier) -> list[str]: ...


@dataclass
class AdaptiveDeploymentTierRequiredLabelRule:
    message: str

    def check(self, item: AdaptiveDeploymentTier) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveDeploymentTierOwnerTeamLengthRule:
    max_length: int

    def check(self, item: AdaptiveDeploymentTier) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveDeploymentTierCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveDeploymentTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveDeploymentTierRequiredNameRule:
    message: str

    def check(self, item: AdaptiveDeploymentTier) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveDeploymentTierBudgetRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveDeploymentTier) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveDeploymentTierValidator:
    """Runs every rule of a adaptive deployment tier."""

    rules: list[AdaptiveDeploymentTierRule]

    def validate(self, item: AdaptiveDeploymentTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveDeploymentTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveDeploymentTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_deployment_tier_validator() -> AdaptiveDeploymentTierValidator:
    return AdaptiveDeploymentTierValidator(
        rules=[AdaptiveDeploymentTierRequiredLabelRule(message="adaptive deployment tier needs an entry"), AdaptiveDeploymentTierOwnerTeamLengthRule(max_length=86400), AdaptiveDeploymentTierCodeLengthRule(max_length=64), AdaptiveDeploymentTierRequiredNameRule(message="adaptive deployment tier needs this field"), AdaptiveDeploymentTierBudgetRangeRule(min=2.4, max=2666.7)],
    )


@dataclass
class AdaptiveDeploymentTierView:
    """How screens and exports show a adaptive deployment tier."""

    code_text: str
    label: str
    owner_team: str
    approved: str
    name: str
    cost: str
    job_id: str
    budget: str
    currency: str
    sample_rate: str
    status_label: str


def to_adaptive_deployment_tier_view(item: AdaptiveDeploymentTier) -> AdaptiveDeploymentTierView:
    return AdaptiveDeploymentTierView(
        code_text=item.code,
        label=truncate(item.label, 40),
        owner_team=item.owner_team,
        approved=f"{item.approved}",
        name=item.name,
        cost=format(item.cost, ".2f"),
        job_id=truncate(item.job_id, 40),
        budget=format(item.budget, ".2f"),
        currency=item.currency,
        sample_rate=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_deployment_tier_views(items: list[AdaptiveDeploymentTier]) -> list[AdaptiveDeploymentTierView]:
    views: list[AdaptiveDeploymentTierView] = []
    for item in items:
        views.append(to_adaptive_deployment_tier_view(item))
    return views


def sum_adaptive_deployment_tier_view(view: AdaptiveDeploymentTierView) -> float:
    parsed_cost = float(view.cost)
    parsed_budget = float(view.budget)
    parsed_sample_rate = float(view.sample_rate)
    return parsed_cost + parsed_budget + parsed_sample_rate


@dataclass
class AdaptiveDeploymentTierReport:
    """Totals of adaptive deployment tiers by owner team."""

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


def build_adaptive_deployment_tier_report(
    title: str,
    items: list[AdaptiveDeploymentTier],
    clock: Clock,
) -> AdaptiveDeploymentTierReport:
    groups: dict[str, list[AdaptiveDeploymentTier]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveDeploymentTier] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return AdaptiveDeploymentTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def adaptive_deployment_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 99882.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 99882.0:
            break
        spent += amount
        accepted += 1
    return accepted


def adaptive_deployment_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.81
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def adaptive_deployment_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def summarize_primary_feature_view_policies_for_tier(items: list[PrimaryFeatureViewPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_adaptive_deployment_tiers_from_policy(
    items: list[PrimaryFeatureViewPolicy],
) -> list[AdaptiveDeploymentTier]:
    out: list[AdaptiveDeploymentTier] = []
    for item in items:
        derived = new_adaptive_deployment_tier(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def plan_adaptive_deployment_tier(item: AdaptiveDeploymentTier) -> str:
    return normalize_scheduled_feature_view_draft_code(item.code)
