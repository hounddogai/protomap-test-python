"""Adaptive replay manifests: the record, its views, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.streaming.consumer_lag.bundle.weighted_consumer_lag_threshold import (
    WeightedConsumerLagThreshold,
    normalize_weighted_consumer_lag_threshold_code,
)
from acme_data.domains.streaming.partition_plan.plan_segment.capped_partition_plan_snapshot import (
    CappedPartitionPlanSnapshot,
    capped_partition_plan_snapshot_bucket,
)
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class AdaptiveReplayManifestStatus(StrEnum):
    """Where a adaptive replay manifest is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AdaptiveReplayManifest:
    """One adaptive replay manifest, with what the planners need to act on it."""

    code: str
    name: str
    minimum: float
    row_count: int
    title: str
    revision: int
    starts_at: int
    status: AdaptiveReplayManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveReplayManifestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveReplayManifestStatus) -> bool:
        match self.status:
            case AdaptiveReplayManifestStatus.DRAFT:
                return next_ == AdaptiveReplayManifestStatus.PENDING
            case AdaptiveReplayManifestStatus.PENDING:
                match next_:
                    case AdaptiveReplayManifestStatus.SUSPENDED:
                        return True
                return False
            case AdaptiveReplayManifestStatus.ACTIVE:
                return next_ == AdaptiveReplayManifestStatus.SUSPENDED
            case AdaptiveReplayManifestStatus.SUSPENDED:
                return next_ == AdaptiveReplayManifestStatus.CLOSED
        return False

    def move_to(self, next_: AdaptiveReplayManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive replay manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_total(self) -> float:
        return round(float(self.revision) + float(self.starts_at), 2)

    def copy(self) -> AdaptiveReplayManifest:
        return AdaptiveReplayManifest(
            code=self.code,
            name=self.name,
            minimum=self.minimum,
            row_count=self.row_count,
            title=self.title,
            revision=self.revision,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_adaptive_replay_manifest(code: str, name: str) -> AdaptiveReplayManifest:
    """Starts a adaptive replay manifest in status draft."""
    return AdaptiveReplayManifest(
        code=code,
        name=name,
        minimum=0.0,
        row_count=0,
        title="",
        revision=0,
        starts_at=0,
        status=AdaptiveReplayManifestStatus.DRAFT,
    )


@dataclass
class AdaptiveReplayManifestView:
    """How screens and exports show a adaptive replay manifest."""

    code: str
    name: str
    minimum_text: str
    row_count: str
    title: str
    revision: str
    starts_at: str
    status_label: str


def to_adaptive_replay_manifest_view(item: AdaptiveReplayManifest) -> AdaptiveReplayManifestView:
    return AdaptiveReplayManifestView(
        code=item.code,
        name=truncate(item.name, 64),
        minimum_text=format(item.minimum, ".2f"),
        row_count=str(item.row_count),
        title=item.title,
        revision=str(item.revision),
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_replay_manifest_views(items: list[AdaptiveReplayManifest]) -> list[AdaptiveReplayManifestView]:
    views: list[AdaptiveReplayManifestView] = []
    for item in items:
        views.append(to_adaptive_replay_manifest_view(item))
    return views


def sum_adaptive_replay_manifest_view(view: AdaptiveReplayManifestView) -> float:
    parsed_minimum = float(view.minimum_text)
    parsed_row_count = int(view.row_count)
    parsed_revision = int(view.revision)
    return parsed_minimum + float(parsed_row_count) + float(parsed_revision)


def probe_adaptive_replay_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-replay-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_adaptive_replay_manifest_code(code: str) -> str:
    """Puts a adaptive replay manifest code in its canonical ARM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ARM-"):
        return clean
    return f"ARM-{clean.replace(' ', '-')}"


def adaptive_replay_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def summarize_capped_partition_plan_snapshots_for_manifest(
    items: list[CappedPartitionPlanSnapshot],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_adaptive_replay_manifests_from_snapshot(
    items: list[CappedPartitionPlanSnapshot],
) -> list[AdaptiveReplayManifest]:
    out: list[AdaptiveReplayManifest] = []
    for item in items:
        derived = new_adaptive_replay_manifest(item.code + "-plan", item.label())
        out.append(derived)
    return out


def merge_adaptive_replay_manifest(item: AdaptiveReplayManifest) -> str:
    return capped_partition_plan_snapshot_bucket(item.net_total())


def summarize_weighted_consumer_lag_thresholds_for_manifest(
    items: list[WeightedConsumerLagThreshold],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_adaptive_replay_manifests_from_threshold(
    items: list[WeightedConsumerLagThreshold],
) -> list[AdaptiveReplayManifest]:
    out: list[AdaptiveReplayManifest] = []
    for item in items:
        derived = new_adaptive_replay_manifest(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def resolve_adaptive_replay_manifest(item: AdaptiveReplayManifest) -> str:
    return normalize_weighted_consumer_lag_threshold_code(item.code)
