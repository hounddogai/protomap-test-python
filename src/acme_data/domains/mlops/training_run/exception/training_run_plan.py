"""Training run plans: the record, its policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.mlops.shadow.template.batched_shadow_template import classify_batched_shadow_template
from acme_data.domains.mlops.shadow.template.primary_shadow_quota import PrimaryShadowQuota
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class TrainingRunPlanStatus(StrEnum):
    """Where a training run plan is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TrainingRunPlan:
    """The record of a training run plan and its current status."""

    code: str
    label: str
    capacity: int
    source: str
    partition: str
    attributes: dict[str, str]
    rate: float
    status: TrainingRunPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunPlanStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunPlanStatus) -> bool:
        match self.status:
            case TrainingRunPlanStatus.IDLE:
                return next_ == TrainingRunPlanStatus.STOPPED
            case TrainingRunPlanStatus.WARMING:
                return next_ == TrainingRunPlanStatus.READY or next_ == TrainingRunPlanStatus.STOPPED
            case TrainingRunPlanStatus.READY:
                return next_ == TrainingRunPlanStatus.DRAINING
            case TrainingRunPlanStatus.DRAINING:
                return next_ == TrainingRunPlanStatus.STOPPED
        return False

    def move_to(self, next_: TrainingRunPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_value(self) -> float:
        return round(self.rate * float(self.capacity), 2)

    def copy(self) -> TrainingRunPlan:
        return TrainingRunPlan(
            code=self.code,
            label=self.label,
            capacity=self.capacity,
            source=self.source,
            partition=self.partition,
            attributes=self.attributes,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_training_run_plan(code: str, label: str) -> TrainingRunPlan:
    """Starts a training run plan in status idle."""
    return TrainingRunPlan(
        code=code,
        label=label,
        capacity=0,
        source="",
        partition="",
        attributes={},
        rate=0.0,
        status=TrainingRunPlanStatus.IDLE,
    )


def classify_training_run_plan(score: float) -> str:
    """Names the band a training run plan score falls in."""
    if score < 55.8:
        return "minimal"
    if score < 72.5:
        return "medium"
    if score < 94.7:
        return "watch"
    return "high"


def merge_training_run_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def training_run_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def training_run_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.1
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_primary_shadow_quotas_for_plan(items: list[PrimaryShadowQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_training_run_plans_from_quota(items: list[PrimaryShadowQuota]) -> list[TrainingRunPlan]:
    out: list[TrainingRunPlan] = []
    for item in items:
        derived = new_training_run_plan(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def reconcile_training_run_plan(item: TrainingRunPlan) -> str:
    return classify_batched_shadow_template(item.weighted_value())
