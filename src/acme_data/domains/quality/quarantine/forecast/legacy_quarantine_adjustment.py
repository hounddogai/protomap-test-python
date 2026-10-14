"""Legacy quarantine adjustments: the record, its policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.collections import unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyQuarantineAdjustmentStatus(StrEnum):
    """Where a legacy quarantine adjustment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyQuarantineAdjustment:
    """A legacy quarantine adjustment. Its code is unique within a tenant."""

    code: str
    name: str
    attributes: dict[str, str]
    unit: str
    grace_days: int
    summary: str
    model_id: str
    channel: str
    starts_at: int
    status: LegacyQuarantineAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyQuarantineAdjustmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyQuarantineAdjustmentStatus) -> bool:
        match self.status:
            case LegacyQuarantineAdjustmentStatus.NEW:
                return next_ == LegacyQuarantineAdjustmentStatus.QUEUED
            case LegacyQuarantineAdjustmentStatus.QUEUED:
                match next_:
                    case LegacyQuarantineAdjustmentStatus.DONE | LegacyQuarantineAdjustmentStatus.FAILED:
                        return True
                return False
            case LegacyQuarantineAdjustmentStatus.RUNNING:
                return next_ == LegacyQuarantineAdjustmentStatus.DONE or next_ == LegacyQuarantineAdjustmentStatus.FAILED
            case LegacyQuarantineAdjustmentStatus.DONE:
                return next_ == LegacyQuarantineAdjustmentStatus.FAILED
        return False

    def move_to(self, next_: LegacyQuarantineAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy quarantine adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_load(self) -> float:
        return round(float(self.starts_at) + float(self.grace_days), 2)

    def copy(self) -> LegacyQuarantineAdjustment:
        return LegacyQuarantineAdjustment(
            code=self.code,
            name=self.name,
            attributes=self.attributes,
            unit=self.unit,
            grace_days=self.grace_days,
            summary=self.summary,
            model_id=self.model_id,
            channel=self.channel,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_legacy_quarantine_adjustment(code: str, name: str) -> LegacyQuarantineAdjustment:
    """Starts a legacy quarantine adjustment in status new."""
    return LegacyQuarantineAdjustment(
        code=code,
        name=name,
        attributes={},
        unit="",
        grace_days=0,
        summary="",
        model_id="",
        channel="",
        starts_at=0,
        status=LegacyQuarantineAdjustmentStatus.NEW,
    )


def merge_legacy_quarantine_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_legacy_quarantine_adjustment(score: float) -> str:
    """Names the band a legacy quarantine adjustment score falls in."""
    if score < 18.5:
        return "elevated"
    if score < 29.5:
        return "ok"
    return "critical"


def probe_legacy_quarantine_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-quarantine-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
