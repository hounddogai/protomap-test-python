"""Batched metric policies: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class BatchedMetricPolicyStatus(StrEnum):
    """Where a batched metric policy is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BatchedMetricPolicy:
    """A batched metric policy as the metric team keeps it."""

    code: str
    label: str
    partition: str
    updated_at: int
    dataset_id: str
    amount: float
    archived: bool
    status: BatchedMetricPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedMetricPolicyStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BatchedMetricPolicyStatus) -> bool:
        match self.status:
            case BatchedMetricPolicyStatus.PLANNED:
                match next_:
                    case BatchedMetricPolicyStatus.COMPLETED | BatchedMetricPolicyStatus.CANCELLED:
                        return True
                return False
            case BatchedMetricPolicyStatus.SCHEDULED:
                match next_:
                    case BatchedMetricPolicyStatus.IN_PROGRESS:
                        return True
                return False
            case BatchedMetricPolicyStatus.IN_PROGRESS:
                match next_:
                    case BatchedMetricPolicyStatus.COMPLETED:
                        return True
                return False
            case BatchedMetricPolicyStatus.COMPLETED:
                match next_:
                    case BatchedMetricPolicyStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedMetricPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched metric policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_total(self) -> float:
        return round(float(self.updated_at) - self.amount, 2)

    def copy(self) -> BatchedMetricPolicy:
        return BatchedMetricPolicy(
            code=self.code,
            label=self.label,
            partition=self.partition,
            updated_at=self.updated_at,
            dataset_id=self.dataset_id,
            amount=self.amount,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_batched_metric_policy(code: str, label: str) -> BatchedMetricPolicy:
    """Starts a batched metric policy in status planned."""
    return BatchedMetricPolicy(
        code=code,
        label=label,
        partition="",
        updated_at=0,
        dataset_id="",
        amount=0.0,
        archived=False,
        status=BatchedMetricPolicyStatus.PLANNED,
    )


class BatchedMetricPolicyRule(Protocol):
    """A rule a batched metric policy must pass. Check returns its problems, or none."""

    def check(self, item: BatchedMetricPolicy) -> list[str]: ...


@dataclass
class BatchedMetricPolicyCodePrefixRule:
    prefix: str

    def check(self, item: BatchedMetricPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedMetricPolicyRequiredPartitionRule:
    message: str

    def check(self, item: BatchedMetricPolicy) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedMetricPolicyAllowedDatasetIdRule:
    allowed: list[str]

    def check(self, item: BatchedMetricPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.dataset_id) in self.allowed:
            return [f"dataset id {item.dataset_id} is duplicated"]
        return []


@dataclass
class BatchedMetricPolicyRequiredLabelRule:
    message: str

    def check(self, item: BatchedMetricPolicy) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedMetricPolicyValidator:
    """Runs every rule of a batched metric policy."""

    rules: list[BatchedMetricPolicyRule]

    def validate(self, item: BatchedMetricPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedMetricPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedMetricPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_metric_policy_validator() -> BatchedMetricPolicyValidator:
    return BatchedMetricPolicyValidator(
        rules=[BatchedMetricPolicyCodePrefixRule(prefix="REF"), BatchedMetricPolicyRequiredPartitionRule(message="batched metric policy needs a value"), BatchedMetricPolicyAllowedDatasetIdRule(allowed=["batched", "fallback", "tiered"]), BatchedMetricPolicyRequiredLabelRule(message="batched metric policy needs this field")],
    )


@dataclass
class BatchedMetricPolicyView:
    """How screens and exports show a batched metric policy."""

    code: str
    label: str
    partition: str
    updated_at: str
    dataset_id_text: str
    amount: str
    archived: str
    status_label: str


def to_batched_metric_policy_view(item: BatchedMetricPolicy) -> BatchedMetricPolicyView:
    return BatchedMetricPolicyView(
        code=item.code,
        label=item.label,
        partition=truncate(item.partition, 120),
        updated_at=str(item.updated_at),
        dataset_id_text=truncate(item.dataset_id, 120),
        amount=format(item.amount, ".2f"),
        archived=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_batched_metric_policy_views(items: list[BatchedMetricPolicy]) -> list[BatchedMetricPolicyView]:
    views: list[BatchedMetricPolicyView] = []
    for item in items:
        views.append(to_batched_metric_policy_view(item))
    return views


def sum_batched_metric_policy_view(view: BatchedMetricPolicyView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_amount = float(view.amount)
    return float(parsed_updated_at) + parsed_amount


def batched_metric_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def batched_metric_policy_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def batched_metric_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.98
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_batched_metric_policy(score: float) -> str:
    """Names the band a batched metric policy score falls in."""
    if score < 9.3:
        return "minimal"
    if score < 21.7:
        return "elevated"
    return "ok"
