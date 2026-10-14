"""Primary experiment mappings: the record, its policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.text import normalize


class PrimaryExperimentMappingStatus(StrEnum):
    """Where a primary experiment mapping is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryExperimentMapping:
    """A primary experiment mapping. Its code is unique within a tenant."""

    code: str
    name: str
    archived: bool
    score: float
    notes: str
    watermark: int
    unit: str
    threshold: float
    channel: str
    column: str
    status: PrimaryExperimentMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryExperimentMappingStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryExperimentMappingStatus) -> bool:
        match self.status:
            case PrimaryExperimentMappingStatus.DRAFT:
                match next_:
                    case PrimaryExperimentMappingStatus.PENDING | PrimaryExperimentMappingStatus.ACTIVE:
                        return True
                return False
            case PrimaryExperimentMappingStatus.PENDING:
                return next_ == PrimaryExperimentMappingStatus.SUSPENDED or next_ == PrimaryExperimentMappingStatus.CLOSED
            case PrimaryExperimentMappingStatus.ACTIVE:
                match next_:
                    case PrimaryExperimentMappingStatus.SUSPENDED:
                        return True
                return False
            case PrimaryExperimentMappingStatus.SUSPENDED:
                match next_:
                    case PrimaryExperimentMappingStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryExperimentMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary experiment mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_volume(self) -> float:
        return round(self.score * self.threshold, 2)

    def copy(self) -> PrimaryExperimentMapping:
        return PrimaryExperimentMapping(
            code=self.code,
            name=self.name,
            archived=self.archived,
            score=self.score,
            notes=self.notes,
            watermark=self.watermark,
            unit=self.unit,
            threshold=self.threshold,
            channel=self.channel,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_primary_experiment_mapping(code: str, name: str) -> PrimaryExperimentMapping:
    """Starts a primary experiment mapping in status draft."""
    return PrimaryExperimentMapping(
        code=code,
        name=name,
        archived=False,
        score=0.0,
        notes="",
        watermark=0,
        unit="",
        threshold=0.0,
        channel="",
        column="",
        status=PrimaryExperimentMappingStatus.DRAFT,
    )


def primary_experiment_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def primary_experiment_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 70991.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 70991.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_primary_experiment_mapping_code(code: str) -> str:
    """Puts a primary experiment mapping code in its canonical PEM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PEM-"):
        return clean
    return f"PEM-{clean.replace(' ', '-')}"
