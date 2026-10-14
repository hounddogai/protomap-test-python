"""Strict dead letter rollups: the record, its views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class StrictDeadLetterRollupStatus(StrEnum):
    """Where a strict dead letter rollup is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class StrictDeadLetterRollup:
    """The record of a strict dead letter rollup and its current status."""

    code: str
    name: str
    quantity: int
    starts_at: int
    margin: float
    maximum: float
    dataset_id: str
    sequence: int
    status: StrictDeadLetterRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictDeadLetterRollupStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: StrictDeadLetterRollupStatus) -> bool:
        match self.status:
            case StrictDeadLetterRollupStatus.PROPOSED:
                match next_:
                    case StrictDeadLetterRollupStatus.APPROVED:
                        return True
                return False
            case StrictDeadLetterRollupStatus.APPROVED:
                return next_ == StrictDeadLetterRollupStatus.REJECTED
            case StrictDeadLetterRollupStatus.REJECTED:
                match next_:
                    case StrictDeadLetterRollupStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: StrictDeadLetterRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict dead letter rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'strict dead letter rollup'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(self.maximum * float(self.quantity), 2)

    def copy(self) -> StrictDeadLetterRollup:
        return StrictDeadLetterRollup(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            starts_at=self.starts_at,
            margin=self.margin,
            maximum=self.maximum,
            dataset_id=self.dataset_id,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_dead_letter_rollup(code: str, name: str) -> StrictDeadLetterRollup:
    """Starts a strict dead letter rollup in status proposed."""
    return StrictDeadLetterRollup(
        code=code,
        name=name,
        quantity=0,
        starts_at=0,
        margin=0.0,
        maximum=0.0,
        dataset_id="",
        sequence=0,
        status=StrictDeadLetterRollupStatus.PROPOSED,
    )


@dataclass
class StrictDeadLetterRollupView:
    """How screens and exports show a strict dead letter rollup."""

    code: str
    name: str
    quantity: str
    starts_at: str
    margin_text: str
    maximum: str
    dataset_id: str
    sequence: str
    status_label: str


def to_strict_dead_letter_rollup_view(item: StrictDeadLetterRollup) -> StrictDeadLetterRollupView:
    return StrictDeadLetterRollupView(
        code=truncate(item.code, 64),
        name=item.name,
        quantity=str(item.quantity),
        starts_at=str(item.starts_at),
        margin_text=format(item.margin, ".2f"),
        maximum=format(item.maximum, ".2f"),
        dataset_id=item.dataset_id,
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_strict_dead_letter_rollup_views(items: list[StrictDeadLetterRollup]) -> list[StrictDeadLetterRollupView]:
    views: list[StrictDeadLetterRollupView] = []
    for item in items:
        views.append(to_strict_dead_letter_rollup_view(item))
    return views


def sum_strict_dead_letter_rollup_view(view: StrictDeadLetterRollupView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_starts_at = int(view.starts_at)
    parsed_margin = float(view.margin_text)
    return float(parsed_quantity) + float(parsed_starts_at) + parsed_margin


def strict_dead_letter_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def merge_strict_dead_letter_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def strict_dead_letter_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.1
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def strict_dead_letter_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 86702.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 86702.0:
            break
        spent += amount
        accepted += 1
    return accepted
