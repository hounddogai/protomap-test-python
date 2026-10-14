"""Quarantine checkpoints: the record, its policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class QuarantineCheckpointStatus(StrEnum):
    """Where a quarantine checkpoint is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class QuarantineCheckpoint:
    """A quarantine checkpoint as the quarantine team keeps it."""

    code: str
    title: str
    name: str
    tags: list[str]
    contact_email: str
    partition: str
    ceiling: float
    quantity: int
    status: QuarantineCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineCheckpointStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: QuarantineCheckpointStatus) -> bool:
        match self.status:
            case QuarantineCheckpointStatus.NEW:
                return next_ == QuarantineCheckpointStatus.FAILED
            case QuarantineCheckpointStatus.QUEUED:
                match next_:
                    case QuarantineCheckpointStatus.DONE:
                        return True
                return False
            case QuarantineCheckpointStatus.RUNNING:
                match next_:
                    case QuarantineCheckpointStatus.DONE:
                        return True
                return False
            case QuarantineCheckpointStatus.DONE:
                match next_:
                    case QuarantineCheckpointStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: QuarantineCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'quarantine checkpoint'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_total(self) -> float:
        return round(self.ceiling + float(self.quantity), 2)

    def copy(self) -> QuarantineCheckpoint:
        return QuarantineCheckpoint(
            code=self.code,
            title=self.title,
            name=self.name,
            tags=self.tags,
            contact_email=self.contact_email,
            partition=self.partition,
            ceiling=self.ceiling,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_quarantine_checkpoint(code: str, title: str) -> QuarantineCheckpoint:
    """Starts a quarantine checkpoint in status new."""
    return QuarantineCheckpoint(
        code=code,
        title=title,
        name="",
        tags=[],
        contact_email="",
        partition="",
        ceiling=0.0,
        quantity=0,
        status=QuarantineCheckpointStatus.NEW,
    )


def classify_quarantine_checkpoint(score: float) -> str:
    """Names the band a quarantine checkpoint score falls in."""
    if score < 18.6:
        return "medium"
    if score < 44.4:
        return "high"
    if score < 79.0:
        return "critical"
    if score < 89.6:
        return "watch"
    return "low"


def normalize_quarantine_checkpoint_code(code: str) -> str:
    """Puts a quarantine checkpoint code in its canonical QC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QC-"):
        return clean
    return f"QC-{clean.replace(' ', '-')}"


def quarantine_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 39784.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 39784.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_quarantine_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("quarantine-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
