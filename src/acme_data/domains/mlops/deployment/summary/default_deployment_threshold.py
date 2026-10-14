"""Default deployment thresholds: the record, its views, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.mlops.feature_view.view_request.feature_view_batch import FeatureViewBatch
from acme_data.domains.mlops.feature_view.view_request.global_feature_view_ledger import (
    classify_global_feature_view_ledger,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultDeploymentThresholdStatus(StrEnum):
    """Where a default deployment threshold is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DefaultDeploymentThreshold:
    """One default deployment threshold, with what the planners need to act on it."""

    code: str
    title: str
    minimum: float
    created_at: int
    segment: str
    grace_days: int
    archived: bool
    description: str
    attributes: dict[str, str]
    status: DefaultDeploymentThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultDeploymentThresholdStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DefaultDeploymentThresholdStatus) -> bool:
        match self.status:
            case DefaultDeploymentThresholdStatus.OPEN:
                match next_:
                    case DefaultDeploymentThresholdStatus.REOPENED:
                        return True
                return False
            case DefaultDeploymentThresholdStatus.IN_REVIEW:
                match next_:
                    case DefaultDeploymentThresholdStatus.REOPENED | DefaultDeploymentThresholdStatus.ARCHIVED:
                        return True
                return False
            case DefaultDeploymentThresholdStatus.RESOLVED:
                return next_ == DefaultDeploymentThresholdStatus.REOPENED or next_ == DefaultDeploymentThresholdStatus.ARCHIVED
            case DefaultDeploymentThresholdStatus.REOPENED:
                return next_ == DefaultDeploymentThresholdStatus.ARCHIVED
        return False

    def move_to(self, next_: DefaultDeploymentThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default deployment threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_total(self) -> float:
        return round(float(self.created_at) + self.minimum, 2)

    def copy(self) -> DefaultDeploymentThreshold:
        return DefaultDeploymentThreshold(
            code=self.code,
            title=self.title,
            minimum=self.minimum,
            created_at=self.created_at,
            segment=self.segment,
            grace_days=self.grace_days,
            archived=self.archived,
            description=self.description,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_default_deployment_threshold(code: str, title: str) -> DefaultDeploymentThreshold:
    """Starts a default deployment threshold in status open."""
    return DefaultDeploymentThreshold(
        code=code,
        title=title,
        minimum=0.0,
        created_at=0,
        segment="",
        grace_days=0,
        archived=False,
        description="",
        attributes={},
        status=DefaultDeploymentThresholdStatus.OPEN,
    )


@dataclass
class DefaultDeploymentThresholdView:
    """How screens and exports show a default deployment threshold."""

    code: str
    title_text: str
    minimum: str
    created_at_text: str
    segment_text: str
    grace_days: str
    archived: str
    description: str
    status_label: str


def to_default_deployment_threshold_view(item: DefaultDeploymentThreshold) -> DefaultDeploymentThresholdView:
    return DefaultDeploymentThresholdView(
        code=item.code,
        title_text=item.title,
        minimum=format(item.minimum, ".2f"),
        created_at_text=str(item.created_at),
        segment_text=truncate(item.segment, 40),
        grace_days=str(item.grace_days),
        archived=f"{item.archived}",
        description=item.description,
        status_label=f"{item.status}".upper(),
    )


def to_default_deployment_threshold_views(
    items: list[DefaultDeploymentThreshold],
) -> list[DefaultDeploymentThresholdView]:
    views: list[DefaultDeploymentThresholdView] = []
    for item in items:
        views.append(to_default_deployment_threshold_view(item))
    return views


def sum_default_deployment_threshold_view(view: DefaultDeploymentThresholdView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_created_at = int(view.created_at_text)
    parsed_grace_days = int(view.grace_days)
    return parsed_minimum + float(parsed_created_at) + float(parsed_grace_days)


@dataclass
class DefaultDeploymentThresholdReport:
    """Totals of default deployment thresholds by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_default_deployment_threshold_report(
    title: str,
    items: list[DefaultDeploymentThreshold],
    clock: Clock,
) -> DefaultDeploymentThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return DefaultDeploymentThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_default_deployment_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-deployment-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_default_deployment_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_deployment_threshold_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def default_deployment_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.58
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_feature_view_batches_for_threshold(items: list[FeatureViewBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_default_deployment_thresholds_from_batch(
    items: list[FeatureViewBatch],
) -> list[DefaultDeploymentThreshold]:
    out: list[DefaultDeploymentThreshold] = []
    for item in items:
        derived = new_default_deployment_threshold(item.code + "-plan", item.label())
        out.append(derived)
    return out


def estimate_default_deployment_threshold(item: DefaultDeploymentThreshold) -> str:
    return classify_global_feature_view_ledger(item.weighted_total())
