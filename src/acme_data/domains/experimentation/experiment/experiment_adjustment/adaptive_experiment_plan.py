"""Adaptive experiment plans: the record, its validation rules, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.reservation.default_metric_plan import DefaultMetricPlan
from acme_data.domains.experimentation.metric.reservation.metric_policy import classify_metric_policy
from acme_data.domains.experimentation.variant.claim.rolling_variant_plan import normalize_rolling_variant_plan_code
from acme_data.domains.experimentation.variant.claim.variant_allocation import VariantAllocation
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class AdaptiveExperimentPlanStatus(StrEnum):
    """Where a adaptive experiment plan is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AdaptiveExperimentPlan:
    """A adaptive experiment plan as the experiment team keeps it."""

    code: str
    title: str
    summary: str
    owner_team: str
    score: float
    threshold: float
    status: AdaptiveExperimentPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveExperimentPlanStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveExperimentPlanStatus) -> bool:
        match self.status:
            case AdaptiveExperimentPlanStatus.REQUESTED:
                match next_:
                    case AdaptiveExperimentPlanStatus.GRANTED:
                        return True
                return False
            case AdaptiveExperimentPlanStatus.GRANTED:
                match next_:
                    case AdaptiveExperimentPlanStatus.REVOKED | AdaptiveExperimentPlanStatus.EXPIRED:
                        return True
                return False
            case AdaptiveExperimentPlanStatus.REVOKED:
                match next_:
                    case AdaptiveExperimentPlanStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveExperimentPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive experiment plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_load(self) -> float:
        return round(self.threshold - self.score, 2)

    def copy(self) -> AdaptiveExperimentPlan:
        return AdaptiveExperimentPlan(
            code=self.code,
            title=self.title,
            summary=self.summary,
            owner_team=self.owner_team,
            score=self.score,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_adaptive_experiment_plan(code: str, title: str) -> AdaptiveExperimentPlan:
    """Starts a adaptive experiment plan in status requested."""
    return AdaptiveExperimentPlan(
        code=code,
        title=title,
        summary="",
        owner_team="",
        score=0.0,
        threshold=0.0,
        status=AdaptiveExperimentPlanStatus.REQUESTED,
    )


class AdaptiveExperimentPlanRule(Protocol):
    """A rule a adaptive experiment plan must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveExperimentPlan) -> list[str]: ...


@dataclass
class AdaptiveExperimentPlanScoreRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveExperimentPlan) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveExperimentPlanCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveExperimentPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveExperimentPlanThresholdRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveExperimentPlan) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveExperimentPlanValidator:
    """Runs every rule of a adaptive experiment plan."""

    rules: list[AdaptiveExperimentPlanRule]

    def validate(self, item: AdaptiveExperimentPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveExperimentPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveExperimentPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_experiment_plan_validator() -> AdaptiveExperimentPlanValidator:
    return AdaptiveExperimentPlanValidator(
        rules=[AdaptiveExperimentPlanScoreRangeRule(min=3.0, max=674.9), AdaptiveExperimentPlanCodePrefixRule(prefix="ACM"), AdaptiveExperimentPlanThresholdRangeRule(min=6.2, max=579.4)],
    )


def classify_adaptive_experiment_plan(score: float) -> str:
    """Names the band a adaptive experiment plan score falls in."""
    if score < 9.2:
        return "low"
    if score < 73.1:
        return "ok"
    if score < 73.3:
        return "critical"
    if score < 91.0:
        return "watch"
    return "medium"


def adaptive_experiment_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.3
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def adaptive_experiment_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 83695.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 83695.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_default_metric_plans_for_plan(items: list[DefaultMetricPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_adaptive_experiment_plans_from_plan(items: list[DefaultMetricPlan]) -> list[AdaptiveExperimentPlan]:
    out: list[AdaptiveExperimentPlan] = []
    for item in items:
        derived = new_adaptive_experiment_plan(item.code + "-plan", item.label())
        out.append(derived)
    return out


def match_adaptive_experiment_plan(item: AdaptiveExperimentPlan) -> str:
    return classify_metric_policy(item.projected_load())


def summarize_variant_allocations_for_plan(items: list[VariantAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_adaptive_experiment_plans_from_allocation(
    items: list[VariantAllocation],
) -> list[AdaptiveExperimentPlan]:
    out: list[AdaptiveExperimentPlan] = []
    for item in items:
        derived = new_adaptive_experiment_plan(item.code + "-copy", item.label())
        out.append(derived)
    return out


def resolve_adaptive_experiment_plan(item: AdaptiveExperimentPlan) -> str:
    return normalize_rolling_variant_plan_code(item.code)
