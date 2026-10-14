"""Strict export quotas: the record, its policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class StrictExportQuotaStatus(StrEnum):
    """Where a strict export quota is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StrictExportQuota:
    """A strict export quota as the export team keeps it."""

    code: str
    name: str
    revision: int
    accuracy: float
    watermark: int
    expires_at: int
    rate: float
    archived: bool
    status: StrictExportQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictExportQuotaStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StrictExportQuotaStatus) -> bool:
        match self.status:
            case StrictExportQuotaStatus.NEW:
                return next_ == StrictExportQuotaStatus.QUEUED
            case StrictExportQuotaStatus.QUEUED:
                match next_:
                    case StrictExportQuotaStatus.FAILED:
                        return True
                return False
            case StrictExportQuotaStatus.RUNNING:
                match next_:
                    case StrictExportQuotaStatus.FAILED:
                        return True
                return False
            case StrictExportQuotaStatus.DONE:
                return next_ == StrictExportQuotaStatus.FAILED
        return False

    def move_to(self, next_: StrictExportQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict export quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_total(self) -> float:
        return round(self.accuracy + self.rate, 2)

    def copy(self) -> StrictExportQuota:
        return StrictExportQuota(
            code=self.code,
            name=self.name,
            revision=self.revision,
            accuracy=self.accuracy,
            watermark=self.watermark,
            expires_at=self.expires_at,
            rate=self.rate,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_export_quota(code: str, name: str) -> StrictExportQuota:
    """Starts a strict export quota in status new."""
    return StrictExportQuota(
        code=code,
        name=name,
        revision=0,
        accuracy=0.0,
        watermark=0,
        expires_at=0,
        rate=0.0,
        archived=False,
        status=StrictExportQuotaStatus.NEW,
    )


def probe_strict_export_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-export-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def strict_export_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def strict_export_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 99740.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 99740.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_strict_export_quota(score: float) -> str:
    """Names the band a strict export quota score falls in."""
    if score < 59.0:
        return "low"
    if score < 59.6:
        return "minimal"
    if score < 64.6:
        return "watch"
    return "elevated"
