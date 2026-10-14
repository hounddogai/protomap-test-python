"""Snapshot assignments: the record, its policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class SnapshotAssignmentStatus(StrEnum):
    """Where a snapshot assignment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SnapshotAssignment:
    """A snapshot assignment as the snapshot team keeps it."""

    code: str
    name: str
    segment: str
    watermark: int
    channel: str
    model_id: str
    partition: str
    sample_rate: float
    owner_id: str
    dataset_id: str
    status: SnapshotAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotAssignmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SnapshotAssignmentStatus) -> bool:
        match self.status:
            case SnapshotAssignmentStatus.REQUESTED:
                match next_:
                    case SnapshotAssignmentStatus.REVOKED | SnapshotAssignmentStatus.EXPIRED:
                        return True
                return False
            case SnapshotAssignmentStatus.GRANTED:
                return next_ == SnapshotAssignmentStatus.REVOKED
            case SnapshotAssignmentStatus.REVOKED:
                return next_ == SnapshotAssignmentStatus.EXPIRED
        return False

    def move_to(self, next_: SnapshotAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_exposure(self) -> float:
        return round(self.sample_rate + float(self.watermark), 2)

    def copy(self) -> SnapshotAssignment:
        return SnapshotAssignment(
            code=self.code,
            name=self.name,
            segment=self.segment,
            watermark=self.watermark,
            channel=self.channel,
            model_id=self.model_id,
            partition=self.partition,
            sample_rate=self.sample_rate,
            owner_id=self.owner_id,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_snapshot_assignment(code: str, name: str) -> SnapshotAssignment:
    """Starts a snapshot assignment in status requested."""
    return SnapshotAssignment(
        code=code,
        name=name,
        segment="",
        watermark=0,
        channel="",
        model_id="",
        partition="",
        sample_rate=0.0,
        owner_id="",
        dataset_id="",
        status=SnapshotAssignmentStatus.REQUESTED,
    )


def snapshot_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 52099.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 52099.0:
            break
        spent += amount
        accepted += 1
    return accepted


def snapshot_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.7
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_snapshot_assignment_code(code: str) -> str:
    """Puts a snapshot assignment code in its canonical SA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SA-"):
        return clean
    return f"SA-{clean.replace(' ', '-')}"
