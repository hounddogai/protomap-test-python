"""Global cell run checkpoints: the record, its validation rules, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.notebook_baseline.lenient_notebook_milestone import (
    LenientNotebookMilestone,
)
from acme_data.domains.notebooks.notebook.notebook_baseline.strict_notebook_claim import (
    classify_strict_notebook_claim,
)
from acme_data.kit.text import normalize


class GlobalCellRunCheckpointStatus(StrEnum):
    """Where a global cell run checkpoint is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GlobalCellRunCheckpoint:
    """A global cell run checkpoint as the cell run team keeps it."""

    code: str
    label: str
    ends_at: int
    ceiling: float
    region: str
    maximum: float
    channel: str
    status: GlobalCellRunCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalCellRunCheckpointStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GlobalCellRunCheckpointStatus) -> bool:
        match self.status:
            case GlobalCellRunCheckpointStatus.DRAFT:
                match next_:
                    case GlobalCellRunCheckpointStatus.CLOSED:
                        return True
                return False
            case GlobalCellRunCheckpointStatus.PENDING:
                match next_:
                    case GlobalCellRunCheckpointStatus.SUSPENDED:
                        return True
                return False
            case GlobalCellRunCheckpointStatus.ACTIVE:
                match next_:
                    case GlobalCellRunCheckpointStatus.SUSPENDED | GlobalCellRunCheckpointStatus.CLOSED:
                        return True
                return False
            case GlobalCellRunCheckpointStatus.SUSPENDED:
                match next_:
                    case GlobalCellRunCheckpointStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalCellRunCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global cell run checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_value(self) -> float:
        return round(float(self.ends_at) - self.maximum, 2)

    def copy(self) -> GlobalCellRunCheckpoint:
        return GlobalCellRunCheckpoint(
            code=self.code,
            label=self.label,
            ends_at=self.ends_at,
            ceiling=self.ceiling,
            region=self.region,
            maximum=self.maximum,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_global_cell_run_checkpoint(code: str, label: str) -> GlobalCellRunCheckpoint:
    """Starts a global cell run checkpoint in status draft."""
    return GlobalCellRunCheckpoint(
        code=code,
        label=label,
        ends_at=0,
        ceiling=0.0,
        region="",
        maximum=0.0,
        channel="",
        status=GlobalCellRunCheckpointStatus.DRAFT,
    )


class GlobalCellRunCheckpointRule(Protocol):
    """A rule a global cell run checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: GlobalCellRunCheckpoint) -> list[str]: ...


@dataclass
class GlobalCellRunCheckpointCeilingRangeRule:
    min: float
    max: float

    def check(self, item: GlobalCellRunCheckpoint) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalCellRunCheckpointRequiredChannelRule:
    message: str

    def check(self, item: GlobalCellRunCheckpoint) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalCellRunCheckpointRegionLengthRule:
    max_length: int

    def check(self, item: GlobalCellRunCheckpoint) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalCellRunCheckpointLabelLengthRule:
    max_length: int

    def check(self, item: GlobalCellRunCheckpoint) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalCellRunCheckpointAllowedCodeRule:
    allowed: list[str]

    def check(self, item: GlobalCellRunCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class GlobalCellRunCheckpointValidator:
    """Runs every rule of a global cell run checkpoint."""

    rules: list[GlobalCellRunCheckpointRule]

    def validate(self, item: GlobalCellRunCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalCellRunCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalCellRunCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_cell_run_checkpoint_validator() -> GlobalCellRunCheckpointValidator:
    return GlobalCellRunCheckpointValidator(
        rules=[GlobalCellRunCheckpointCeilingRangeRule(min=2.4, max=4185.5), GlobalCellRunCheckpointRequiredChannelRule(message="global cell run checkpoint needs this field"), GlobalCellRunCheckpointRegionLengthRule(max_length=3600), GlobalCellRunCheckpointLabelLengthRule(max_length=3600), GlobalCellRunCheckpointAllowedCodeRule(allowed=["lenient", "weighted", "weighted"])],
    )


def normalize_global_cell_run_checkpoint_code(code: str) -> str:
    """Puts a global cell run checkpoint code in its canonical GCRC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GCRC-"):
        return clean
    return f"GCRC-{clean.replace(' ', '-')}"


def global_cell_run_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def summarize_lenient_notebook_milestones_for_checkpoint(items: list[LenientNotebookMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_global_cell_run_checkpoints_from_milestone(
    items: list[LenientNotebookMilestone],
) -> list[GlobalCellRunCheckpoint]:
    out: list[GlobalCellRunCheckpoint] = []
    for item in items:
        derived = new_global_cell_run_checkpoint(item.code + "-next", item.label())
        out.append(derived)
    return out


def compute_global_cell_run_checkpoint(item: GlobalCellRunCheckpoint) -> str:
    return classify_strict_notebook_claim(item.net_value())
