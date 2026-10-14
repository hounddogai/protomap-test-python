"""Weighted deployment windows: the record, its policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class WeightedDeploymentWindowStatus(StrEnum):
    """Where a weighted deployment window is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WeightedDeploymentWindow:
    """The record of a weighted deployment window and its current status."""

    code: str
    label: str
    region: str
    quantity: int
    feature_name: str
    job_id: str
    grace_days: int
    row_count: int
    sequence: int
    status: WeightedDeploymentWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedDeploymentWindowStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WeightedDeploymentWindowStatus) -> bool:
        match self.status:
            case WeightedDeploymentWindowStatus.IDLE:
                match next_:
                    case WeightedDeploymentWindowStatus.DRAINING | WeightedDeploymentWindowStatus.STOPPED:
                        return True
                return False
            case WeightedDeploymentWindowStatus.WARMING:
                return next_ == WeightedDeploymentWindowStatus.READY
            case WeightedDeploymentWindowStatus.READY:
                match next_:
                    case WeightedDeploymentWindowStatus.DRAINING:
                        return True
                return False
            case WeightedDeploymentWindowStatus.DRAINING:
                match next_:
                    case WeightedDeploymentWindowStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedDeploymentWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted deployment window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_exposure(self) -> float:
        return round(float(self.quantity) * float(self.sequence), 2)

    def copy(self) -> WeightedDeploymentWindow:
        return WeightedDeploymentWindow(
            code=self.code,
            label=self.label,
            region=self.region,
            quantity=self.quantity,
            feature_name=self.feature_name,
            job_id=self.job_id,
            grace_days=self.grace_days,
            row_count=self.row_count,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_weighted_deployment_window(code: str, label: str) -> WeightedDeploymentWindow:
    """Starts a weighted deployment window in status idle."""
    return WeightedDeploymentWindow(
        code=code,
        label=label,
        region="",
        quantity=0,
        feature_name="",
        job_id="",
        grace_days=0,
        row_count=0,
        sequence=0,
        status=WeightedDeploymentWindowStatus.IDLE,
    )


def weighted_deployment_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.12
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_weighted_deployment_window(score: float) -> str:
    """Names the band a weighted deployment window score falls in."""
    if score < 9.4:
        return "critical"
    if score < 18.7:
        return "elevated"
    return "high"


def weighted_deployment_window_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
