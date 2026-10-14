"""Pending dead letter manifests: the record, its views, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.streaming.consumer_lag.profile.pending_consumer_lag_profile import PendingConsumerLagProfile
from acme_data.domains.streaming.consumer_lag.profile.strict_consumer_lag_claim import (
    normalize_strict_consumer_lag_claim_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingDeadLetterManifestStatus(StrEnum):
    """Where a pending dead letter manifest is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PendingDeadLetterManifest:
    """One pending dead letter manifest, with what the planners need to act on it."""

    code: str
    title: str
    owner_team: str
    source: str
    archived: bool
    checksum: str
    discount: float
    schema_version: int
    status: PendingDeadLetterManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingDeadLetterManifestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PendingDeadLetterManifestStatus) -> bool:
        match self.status:
            case PendingDeadLetterManifestStatus.PROPOSED:
                return next_ == PendingDeadLetterManifestStatus.WITHDRAWN
            case PendingDeadLetterManifestStatus.APPROVED:
                return next_ == PendingDeadLetterManifestStatus.REJECTED or next_ == PendingDeadLetterManifestStatus.WITHDRAWN
            case PendingDeadLetterManifestStatus.REJECTED:
                return next_ == PendingDeadLetterManifestStatus.WITHDRAWN
        return False

    def move_to(self, next_: PendingDeadLetterManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending dead letter manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_value(self) -> float:
        return round(float(self.schema_version) - self.discount, 2)

    def copy(self) -> PendingDeadLetterManifest:
        return PendingDeadLetterManifest(
            code=self.code,
            title=self.title,
            owner_team=self.owner_team,
            source=self.source,
            archived=self.archived,
            checksum=self.checksum,
            discount=self.discount,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_pending_dead_letter_manifest(code: str, title: str) -> PendingDeadLetterManifest:
    """Starts a pending dead letter manifest in status proposed."""
    return PendingDeadLetterManifest(
        code=code,
        title=title,
        owner_team="",
        source="",
        archived=False,
        checksum="",
        discount=0.0,
        schema_version=0,
        status=PendingDeadLetterManifestStatus.PROPOSED,
    )


@dataclass
class PendingDeadLetterManifestView:
    """How screens and exports show a pending dead letter manifest."""

    code_text: str
    title: str
    owner_team: str
    source: str
    archived: str
    checksum: str
    discount: str
    schema_version: str
    status_label: str


def to_pending_dead_letter_manifest_view(item: PendingDeadLetterManifest) -> PendingDeadLetterManifestView:
    return PendingDeadLetterManifestView(
        code_text=item.code,
        title=truncate(item.title, 80),
        owner_team=item.owner_team,
        source=truncate(item.source, 64),
        archived=f"{item.archived}",
        checksum=truncate(item.checksum, 120),
        discount=format(item.discount, ".2f"),
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_pending_dead_letter_manifest_views(
    items: list[PendingDeadLetterManifest],
) -> list[PendingDeadLetterManifestView]:
    views: list[PendingDeadLetterManifestView] = []
    for item in items:
        views.append(to_pending_dead_letter_manifest_view(item))
    return views


def sum_pending_dead_letter_manifest_view(view: PendingDeadLetterManifestView) -> float:
    parsed_discount = float(view.discount)
    parsed_schema_version = int(view.schema_version)
    return parsed_discount + float(parsed_schema_version)


@dataclass
class PendingDeadLetterManifestReport:
    """Totals of pending dead letter manifests by owner team."""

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


def build_pending_dead_letter_manifest_report(
    title: str,
    items: list[PendingDeadLetterManifest],
    clock: Clock,
) -> PendingDeadLetterManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return PendingDeadLetterManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def pending_dead_letter_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def probe_pending_dead_letter_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-dead-letter-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_pending_consumer_lag_profiles_for_manifest(
    items: list[PendingConsumerLagProfile],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_pending_dead_letter_manifests_from_profile(
    items: list[PendingConsumerLagProfile],
) -> list[PendingDeadLetterManifest]:
    out: list[PendingDeadLetterManifest] = []
    for item in items:
        derived = new_pending_dead_letter_manifest(item.code + "-draft", item.label())
        out.append(derived)
    return out


def estimate_pending_dead_letter_manifest(item: PendingDeadLetterManifest) -> str:
    return normalize_strict_consumer_lag_claim_code(item.code)
