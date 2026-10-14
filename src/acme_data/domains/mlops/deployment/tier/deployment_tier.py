"""Deployment tiers: the record, its policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DeploymentTierStatus(StrEnum):
    """Where a deployment tier is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DeploymentTier:
    """A deployment tier. Its code is unique within a tenant."""

    code: str
    name: str
    phone: str
    summary: str
    starts_at: int
    status: DeploymentTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentTierStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DeploymentTierStatus) -> bool:
        match self.status:
            case DeploymentTierStatus.NEW:
                match next_:
                    case DeploymentTierStatus.FAILED:
                        return True
                return False
            case DeploymentTierStatus.QUEUED:
                return next_ == DeploymentTierStatus.DONE
            case DeploymentTierStatus.RUNNING:
                match next_:
                    case DeploymentTierStatus.FAILED:
                        return True
                return False
            case DeploymentTierStatus.DONE:
                match next_:
                    case DeploymentTierStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: DeploymentTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return float(self.starts_at)

    def copy(self) -> DeploymentTier:
        return DeploymentTier(
            code=self.code,
            name=self.name,
            phone=self.phone,
            summary=self.summary,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_deployment_tier(code: str, name: str) -> DeploymentTier:
    """Starts a deployment tier in status new."""
    return DeploymentTier(code=code, name=name, phone="", summary="", starts_at=0, status=DeploymentTierStatus.NEW)


def probe_deployment_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("deployment-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def deployment_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 80122.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 80122.0:
            break
        spent += amount
        accepted += 1
    return accepted


def deployment_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def classify_deployment_tier(score: float) -> str:
    """Names the band a deployment tier score falls in."""
    if score < 19.9:
        return "medium"
    if score < 33.5:
        return "critical"
    if score < 47.1:
        return "ok"
    if score < 86.0:
        return "high"
    return "low"
