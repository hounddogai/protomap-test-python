"""Adaptive deployment allocations: the record, its validation rules, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.primary_evaluation_tier.evaluation_snapshot import (
    normalize_evaluation_snapshot_code,
)
from acme_data.domains.mlops.evaluation.primary_evaluation_tier.fallback_evaluation_record import (
    FallbackEvaluationRecord,
)
from acme_data.domains.mlops.feature_view.view_target.adaptive_feature_view_target import AdaptiveFeatureViewTarget
from acme_data.domains.mlops.feature_view.view_target.fallback_feature_view_score import (
    fallback_feature_view_score_bucket,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class AdaptiveDeploymentAllocationStatus(StrEnum):
    """Where a adaptive deployment allocation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AdaptiveDeploymentAllocation:
    """The record of a adaptive deployment allocation and its current status."""

    code: str
    name: str
    currency: str
    window_days: int
    margin: float
    schema_version: int
    feature_name: str
    owner_team: str
    starts_at: int
    score: float
    model_id: str
    status: AdaptiveDeploymentAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveDeploymentAllocationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveDeploymentAllocationStatus) -> bool:
        match self.status:
            case AdaptiveDeploymentAllocationStatus.CREATED:
                return next_ == AdaptiveDeploymentAllocationStatus.PUBLISHED or next_ == AdaptiveDeploymentAllocationStatus.RETIRED
            case AdaptiveDeploymentAllocationStatus.VALIDATED:
                match next_:
                    case AdaptiveDeploymentAllocationStatus.RETIRED:
                        return True
                return False
            case AdaptiveDeploymentAllocationStatus.PUBLISHED:
                match next_:
                    case AdaptiveDeploymentAllocationStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveDeploymentAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive deployment allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{'adaptive deployment allocation'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.starts_at) * self.score, 2)

    def copy(self) -> AdaptiveDeploymentAllocation:
        return AdaptiveDeploymentAllocation(
            code=self.code,
            name=self.name,
            currency=self.currency,
            window_days=self.window_days,
            margin=self.margin,
            schema_version=self.schema_version,
            feature_name=self.feature_name,
            owner_team=self.owner_team,
            starts_at=self.starts_at,
            score=self.score,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_adaptive_deployment_allocation(code: str, name: str) -> AdaptiveDeploymentAllocation:
    """Starts a adaptive deployment allocation in status created."""
    return AdaptiveDeploymentAllocation(
        code=code,
        name=name,
        currency="",
        window_days=0,
        margin=0.0,
        schema_version=0,
        feature_name="",
        owner_team="",
        starts_at=0,
        score=0.0,
        model_id="",
        status=AdaptiveDeploymentAllocationStatus.CREATED,
    )


class AdaptiveDeploymentAllocationRule(Protocol):
    """A rule a adaptive deployment allocation must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveDeploymentAllocation) -> list[str]: ...


@dataclass
class AdaptiveDeploymentAllocationAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: AdaptiveDeploymentAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is out of range"]
        return []


@dataclass
class AdaptiveDeploymentAllocationCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveDeploymentAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveDeploymentAllocationStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveDeploymentAllocation) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveDeploymentAllocationRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveDeploymentAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveDeploymentAllocationValidator:
    """Runs every rule of a adaptive deployment allocation."""

    rules: list[AdaptiveDeploymentAllocationRule]

    def validate(self, item: AdaptiveDeploymentAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveDeploymentAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveDeploymentAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_deployment_allocation_validator() -> AdaptiveDeploymentAllocationValidator:
    return AdaptiveDeploymentAllocationValidator(
        rules=[AdaptiveDeploymentAllocationAllowedOwnerTeamRule(allowed=["lenient", "weighted"]), AdaptiveDeploymentAllocationCodePrefixRule(prefix="ACM"), AdaptiveDeploymentAllocationStartsAtRangeRule(min=3600, max=86400), AdaptiveDeploymentAllocationRequiredCodeRule(message="adaptive deployment allocation needs an entry")],
    )


class AdaptiveDeploymentAllocationAdjuster(Protocol):
    """One step of the adaptive deployment allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveDeploymentAllocation, value: float) -> float: ...


@dataclass
class MinimumAdaptiveDeploymentAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveDeploymentAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedAdaptiveDeploymentAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveDeploymentAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentAdaptiveDeploymentAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveDeploymentAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveDeploymentAllocationEngine:
    """Runs the adaptive deployment allocation steps in order and keeps a trace of each."""

    steps: list[AdaptiveDeploymentAllocationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveDeploymentAllocation) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveDeploymentAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_deployment_allocation_engine(flags: Registry) -> AdaptiveDeploymentAllocationEngine:
    return AdaptiveDeploymentAllocationEngine(
        steps=[MinimumAdaptiveDeploymentAllocationAdjuster(minimum=40.8), FlaggedAdaptiveDeploymentAllocationAdjuster(flags=flags, flag="adaptive-deployment-allocation-strict", percent=-6.8), PercentAdaptiveDeploymentAllocationAdjuster(percent=-21.7)],
        trace=[],
        floor=1.6,
        ceiling=82000.7,
    )


@dataclass
class AdaptiveDeploymentAllocationView:
    """How screens and exports show a adaptive deployment allocation."""

    code: str
    name_text: str
    currency: str
    window_days: str
    margin: str
    schema_version_text: str
    feature_name: str
    owner_team: str
    starts_at: str
    score: str
    model_id_text: str
    status_label: str


def to_adaptive_deployment_allocation_view(item: AdaptiveDeploymentAllocation) -> AdaptiveDeploymentAllocationView:
    return AdaptiveDeploymentAllocationView(
        code=item.code,
        name_text=item.name,
        currency=item.currency,
        window_days=str(item.window_days),
        margin=format(item.margin, ".2f"),
        schema_version_text=str(item.schema_version),
        feature_name=item.feature_name,
        owner_team=item.owner_team,
        starts_at=str(item.starts_at),
        score=format(item.score, ".2f"),
        model_id_text=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_deployment_allocation_views(
    items: list[AdaptiveDeploymentAllocation],
) -> list[AdaptiveDeploymentAllocationView]:
    views: list[AdaptiveDeploymentAllocationView] = []
    for item in items:
        views.append(to_adaptive_deployment_allocation_view(item))
    return views


def sum_adaptive_deployment_allocation_view(view: AdaptiveDeploymentAllocationView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_margin = float(view.margin)
    parsed_schema_version = int(view.schema_version_text)
    return float(parsed_window_days) + parsed_margin + float(parsed_schema_version)


def normalize_adaptive_deployment_allocation_code(code: str) -> str:
    """Puts a adaptive deployment allocation code in its canonical ADA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ADA-"):
        return clean
    return f"ADA-{clean.replace(' ', '-')}"


def adaptive_deployment_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def merge_adaptive_deployment_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_adaptive_feature_view_targets_for_allocation(
    items: list[AdaptiveFeatureViewTarget],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_adaptive_deployment_allocations_from_target(
    items: list[AdaptiveFeatureViewTarget],
) -> list[AdaptiveDeploymentAllocation]:
    out: list[AdaptiveDeploymentAllocation] = []
    for item in items:
        derived = new_adaptive_deployment_allocation(item.code + "-copy", item.label())
        out.append(derived)
    return out


def allocate_adaptive_deployment_allocation(item: AdaptiveDeploymentAllocation) -> str:
    return fallback_feature_view_score_bucket(item.projected_exposure())


def summarize_fallback_evaluation_records_for_allocation(items: list[FallbackEvaluationRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_adaptive_deployment_allocations_from_record(
    items: list[FallbackEvaluationRecord],
) -> list[AdaptiveDeploymentAllocation]:
    out: list[AdaptiveDeploymentAllocation] = []
    for item in items:
        derived = new_adaptive_deployment_allocation(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def estimate_adaptive_deployment_allocation(item: AdaptiveDeploymentAllocation) -> str:
    return normalize_evaluation_snapshot_code(item.code)
