"""Experiment assignments: the record, its views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.collections import unique_strings
from acme_data.kit.text import normalize, truncate


class ExperimentAssignmentStatus(StrEnum):
    """Where a experiment assignment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ExperimentAssignment:
    """A experiment assignment. Its code is unique within a tenant."""

    code: str
    title: str
    source: str
    bytes_scanned: int
    attempts: int
    label: str
    batch_size: int
    floor_value: float
    revision: int
    status: ExperimentAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentAssignmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ExperimentAssignmentStatus) -> bool:
        match self.status:
            case ExperimentAssignmentStatus.PROPOSED:
                match next_:
                    case ExperimentAssignmentStatus.REJECTED | ExperimentAssignmentStatus.WITHDRAWN:
                        return True
                return False
            case ExperimentAssignmentStatus.APPROVED:
                return next_ == ExperimentAssignmentStatus.WITHDRAWN
            case ExperimentAssignmentStatus.REJECTED:
                match next_:
                    case ExperimentAssignmentStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ExperimentAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_exposure(self) -> float:
        return round(float(self.bytes_scanned) * self.floor_value, 2)

    def copy(self) -> ExperimentAssignment:
        return ExperimentAssignment(
            code=self.code,
            title=self.title,
            source=self.source,
            bytes_scanned=self.bytes_scanned,
            attempts=self.attempts,
            label=self.label,
            batch_size=self.batch_size,
            floor_value=self.floor_value,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_experiment_assignment(code: str, title: str) -> ExperimentAssignment:
    """Starts a experiment assignment in status proposed."""
    return ExperimentAssignment(
        code=code,
        title=title,
        source="",
        bytes_scanned=0,
        attempts=0,
        label="",
        batch_size=0,
        floor_value=0.0,
        revision=0,
        status=ExperimentAssignmentStatus.PROPOSED,
    )


@dataclass
class ExperimentAssignmentView:
    """How screens and exports show a experiment assignment."""

    code: str
    title: str
    source: str
    bytes_scanned: str
    attempts: str
    label: str
    batch_size: str
    floor_value: str
    revision: str
    status_label: str


def to_experiment_assignment_view(item: ExperimentAssignment) -> ExperimentAssignmentView:
    return ExperimentAssignmentView(
        code=item.code,
        title=item.title,
        source=truncate(item.source, 40),
        bytes_scanned=str(item.bytes_scanned),
        attempts=str(item.attempts),
        label=item.label,
        batch_size=str(item.batch_size),
        floor_value=format(item.floor_value, ".2f"),
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_experiment_assignment_views(items: list[ExperimentAssignment]) -> list[ExperimentAssignmentView]:
    views: list[ExperimentAssignmentView] = []
    for item in items:
        views.append(to_experiment_assignment_view(item))
    return views


def sum_experiment_assignment_view(view: ExperimentAssignmentView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_attempts = int(view.attempts)
    parsed_batch_size = int(view.batch_size)
    return float(parsed_bytes_scanned) + float(parsed_attempts) + float(parsed_batch_size)


def merge_experiment_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def experiment_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 84275.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 84275.0:
            break
        spent += amount
        accepted += 1
    return accepted
