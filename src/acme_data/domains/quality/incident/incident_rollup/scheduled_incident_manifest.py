"""Scheduled incident manifests: the record, its views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.collections import unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduledIncidentManifestStatus(StrEnum):
    """Where a scheduled incident manifest is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledIncidentManifest:
    """One scheduled incident manifest, with what the planners need to act on it."""

    code: str
    title: str
    starts_at: int
    sample_rate: float
    discount: float
    status: ScheduledIncidentManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledIncidentManifestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledIncidentManifestStatus) -> bool:
        match self.status:
            case ScheduledIncidentManifestStatus.REQUESTED:
                match next_:
                    case ScheduledIncidentManifestStatus.REVOKED:
                        return True
                return False
            case ScheduledIncidentManifestStatus.GRANTED:
                match next_:
                    case ScheduledIncidentManifestStatus.REVOKED | ScheduledIncidentManifestStatus.EXPIRED:
                        return True
                return False
            case ScheduledIncidentManifestStatus.REVOKED:
                return next_ == ScheduledIncidentManifestStatus.EXPIRED
        return False

    def move_to(self, next_: ScheduledIncidentManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled incident manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'scheduled incident manifest'} {self.code}"

    def projected_total(self) -> float:
        return round(self.sample_rate + self.discount, 2)

    def copy(self) -> ScheduledIncidentManifest:
        return ScheduledIncidentManifest(
            code=self.code,
            title=self.title,
            starts_at=self.starts_at,
            sample_rate=self.sample_rate,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_incident_manifest(code: str, title: str) -> ScheduledIncidentManifest:
    """Starts a scheduled incident manifest in status requested."""
    return ScheduledIncidentManifest(
        code=code,
        title=title,
        starts_at=0,
        sample_rate=0.0,
        discount=0.0,
        status=ScheduledIncidentManifestStatus.REQUESTED,
    )


@dataclass
class ScheduledIncidentManifestView:
    """How screens and exports show a scheduled incident manifest."""

    code_text: str
    title: str
    starts_at: str
    sample_rate: str
    discount: str
    status_label: str


def to_scheduled_incident_manifest_view(item: ScheduledIncidentManifest) -> ScheduledIncidentManifestView:
    return ScheduledIncidentManifestView(
        code_text=item.code,
        title=item.title,
        starts_at=str(item.starts_at),
        sample_rate=format(item.sample_rate, ".2f"),
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_incident_manifest_views(
    items: list[ScheduledIncidentManifest],
) -> list[ScheduledIncidentManifestView]:
    views: list[ScheduledIncidentManifestView] = []
    for item in items:
        views.append(to_scheduled_incident_manifest_view(item))
    return views


def sum_scheduled_incident_manifest_view(view: ScheduledIncidentManifestView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_sample_rate = float(view.sample_rate)
    parsed_discount = float(view.discount)
    return float(parsed_starts_at) + parsed_sample_rate + parsed_discount


def probe_scheduled_incident_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-incident-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_scheduled_incident_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
