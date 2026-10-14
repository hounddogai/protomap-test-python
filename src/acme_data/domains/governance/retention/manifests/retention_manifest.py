"""Retention manifests: the record, its policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RetentionManifestStatus(StrEnum):
    """Where a retention manifest is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RetentionManifest:
    """A retention manifest. Its code is unique within a tenant."""

    code: str
    label: str
    contact_email: str
    category: str
    partition: str
    timezone: str
    cost: float
    notes: str
    rate: float
    status: RetentionManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionManifestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RetentionManifestStatus) -> bool:
        match self.status:
            case RetentionManifestStatus.CREATED:
                return next_ == RetentionManifestStatus.PUBLISHED or next_ == RetentionManifestStatus.RETIRED
            case RetentionManifestStatus.VALIDATED:
                match next_:
                    case RetentionManifestStatus.PUBLISHED | RetentionManifestStatus.RETIRED:
                        return True
                return False
            case RetentionManifestStatus.PUBLISHED:
                return next_ == RetentionManifestStatus.RETIRED
        return False

    def move_to(self, next_: RetentionManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_exposure(self) -> float:
        return round(self.rate - self.cost, 2)

    def copy(self) -> RetentionManifest:
        return RetentionManifest(
            code=self.code,
            label=self.label,
            contact_email=self.contact_email,
            category=self.category,
            partition=self.partition,
            timezone=self.timezone,
            cost=self.cost,
            notes=self.notes,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_retention_manifest(code: str, label: str) -> RetentionManifest:
    """Starts a retention manifest in status created."""
    return RetentionManifest(
        code=code,
        label=label,
        contact_email="",
        category="",
        partition="",
        timezone="",
        cost=0.0,
        notes="",
        rate=0.0,
        status=RetentionManifestStatus.CREATED,
    )


def retention_manifest_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_retention_manifest(score: float) -> str:
    """Names the band a retention manifest score falls in."""
    if score < 27.3:
        return "low"
    if score < 28.0:
        return "high"
    if score < 72.5:
        return "ok"
    return "minimal"


def retention_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.91
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_retention_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("retention-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
