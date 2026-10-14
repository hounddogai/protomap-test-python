"""Classification checkpoints: the record, its calculation, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.steward.allocation.steward_allocation import (
    StewardAllocation,
    steward_allocation_bucket,
)
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ClassificationCheckpointStatus(StrEnum):
    """Where a classification checkpoint is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ClassificationCheckpoint:
    """The record of a classification checkpoint and its current status."""

    code: str
    name: str
    column: str
    job_id: str
    tags: list[str]
    amount: float
    status: ClassificationCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationCheckpointStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ClassificationCheckpointStatus) -> bool:
        match self.status:
            case ClassificationCheckpointStatus.DRAFT:
                return next_ == ClassificationCheckpointStatus.SUSPENDED or next_ == ClassificationCheckpointStatus.CLOSED
            case ClassificationCheckpointStatus.PENDING:
                return next_ == ClassificationCheckpointStatus.SUSPENDED or next_ == ClassificationCheckpointStatus.CLOSED
            case ClassificationCheckpointStatus.ACTIVE:
                match next_:
                    case ClassificationCheckpointStatus.SUSPENDED:
                        return True
                return False
            case ClassificationCheckpointStatus.SUSPENDED:
                return next_ == ClassificationCheckpointStatus.CLOSED
        return False

    def move_to(self, next_: ClassificationCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> ClassificationCheckpoint:
        return ClassificationCheckpoint(
            code=self.code,
            name=self.name,
            column=self.column,
            job_id=self.job_id,
            tags=self.tags,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_classification_checkpoint(code: str, name: str) -> ClassificationCheckpoint:
    """Starts a classification checkpoint in status draft."""
    return ClassificationCheckpoint(
        code=code,
        name=name,
        column="",
        job_id="",
        tags=[],
        amount=0.0,
        status=ClassificationCheckpointStatus.DRAFT,
    )


class ClassificationCheckpointFactor(Protocol):
    """One step of the classification checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ClassificationCheckpoint, value: float) -> float: ...


@dataclass
class ClassificationCheckpointAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: ClassificationCheckpoint, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class CapClassificationCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ClassificationCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentClassificationCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ClassificationCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameClassificationCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ClassificationCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingClassificationCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ClassificationCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ClassificationCheckpointEngine:
    """Runs the classification checkpoint steps in order and keeps a trace of each."""

    steps: list[ClassificationCheckpointFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ClassificationCheckpoint) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ClassificationCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_classification_checkpoint_engine() -> ClassificationCheckpointEngine:
    return ClassificationCheckpointEngine(
        steps=[ClassificationCheckpointAmountOffsetAdjuster(weight=1.64), CapClassificationCheckpointAdjuster(cap=5764.0), PercentClassificationCheckpointAdjuster(percent=-10.7), NameClassificationCheckpointAdjuster(factors={"south": 1.11, "retail": 0.92, "central": 0.74}), RoundingClassificationCheckpointAdjuster(step=0.25)],
        trace=[],
        floor=2.6,
        ceiling=87157.1,
    )


@dataclass
class ClassificationCheckpointView:
    """How screens and exports show a classification checkpoint."""

    code: str
    name: str
    column: str
    job_id: str
    amount_text: str
    status_label: str


def to_classification_checkpoint_view(item: ClassificationCheckpoint) -> ClassificationCheckpointView:
    return ClassificationCheckpointView(
        code=item.code,
        name=truncate(item.name, 40),
        column=truncate(item.column, 40),
        job_id=truncate(item.job_id, 80),
        amount_text=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_classification_checkpoint_views(items: list[ClassificationCheckpoint]) -> list[ClassificationCheckpointView]:
    views: list[ClassificationCheckpointView] = []
    for item in items:
        views.append(to_classification_checkpoint_view(item))
    return views


def sum_classification_checkpoint_view(view: ClassificationCheckpointView) -> float:
    parsed_amount = float(view.amount_text)
    return parsed_amount


def classification_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.82
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_classification_checkpoint(score: float) -> str:
    """Names the band a classification checkpoint score falls in."""
    if score < 40.1:
        return "watch"
    if score < 61.2:
        return "ok"
    if score < 80.8:
        return "minimal"
    return "critical"


def summarize_steward_allocations_for_checkpoint(items: list[StewardAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_classification_checkpoints_from_allocation(
    items: list[StewardAllocation],
) -> list[ClassificationCheckpoint]:
    out: list[ClassificationCheckpoint] = []
    for item in items:
        derived = new_classification_checkpoint(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def apply_classification_checkpoint(item: ClassificationCheckpoint) -> str:
    return steward_allocation_bucket(item.measured_value())
