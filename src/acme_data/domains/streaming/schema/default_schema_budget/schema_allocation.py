"""Schema allocations: the record, its views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.streaming.dead_letter.assignment.fallback_dead_letter_tier import (
    fallback_dead_letter_tier_weight,
)
from acme_data.domains.streaming.dead_letter.assignment.lenient_dead_letter_assignment import (
    LenientDeadLetterAssignment,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class SchemaAllocationStatus(StrEnum):
    """Where a schema allocation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class SchemaAllocation:
    """A schema allocation. Its code is unique within a tenant."""

    code: str
    label: str
    duration_minutes: int
    checksum: str
    pinned: bool
    quantity: int
    visible: bool
    sequence: int
    segment: str
    status: SchemaAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaAllocationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: SchemaAllocationStatus) -> bool:
        match self.status:
            case SchemaAllocationStatus.PLANNED:
                match next_:
                    case SchemaAllocationStatus.SCHEDULED:
                        return True
                return False
            case SchemaAllocationStatus.SCHEDULED:
                match next_:
                    case SchemaAllocationStatus.IN_PROGRESS | SchemaAllocationStatus.COMPLETED:
                        return True
                return False
            case SchemaAllocationStatus.IN_PROGRESS:
                return next_ == SchemaAllocationStatus.CANCELLED
            case SchemaAllocationStatus.COMPLETED:
                return next_ == SchemaAllocationStatus.CANCELLED
        return False

    def move_to(self, next_: SchemaAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_load(self) -> float:
        return round(float(self.duration_minutes) + float(self.quantity), 2)

    def copy(self) -> SchemaAllocation:
        return SchemaAllocation(
            code=self.code,
            label=self.label,
            duration_minutes=self.duration_minutes,
            checksum=self.checksum,
            pinned=self.pinned,
            quantity=self.quantity,
            visible=self.visible,
            sequence=self.sequence,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_schema_allocation(code: str, label: str) -> SchemaAllocation:
    """Starts a schema allocation in status planned."""
    return SchemaAllocation(
        code=code,
        label=label,
        duration_minutes=0,
        checksum="",
        pinned=False,
        quantity=0,
        visible=False,
        sequence=0,
        segment="",
        status=SchemaAllocationStatus.PLANNED,
    )


@dataclass
class SchemaAllocationView:
    """How screens and exports show a schema allocation."""

    code: str
    label: str
    duration_minutes: str
    checksum_text: str
    pinned: str
    quantity: str
    visible: str
    sequence_text: str
    segment: str
    status_label: str


def to_schema_allocation_view(item: SchemaAllocation) -> SchemaAllocationView:
    return SchemaAllocationView(
        code=item.code,
        label=truncate(item.label, 64),
        duration_minutes=str(item.duration_minutes),
        checksum_text=item.checksum,
        pinned=f"{item.pinned}",
        quantity=str(item.quantity),
        visible=f"{item.visible}",
        sequence_text=str(item.sequence),
        segment=truncate(item.segment, 80),
        status_label=f"{item.status}".upper(),
    )


def to_schema_allocation_views(items: list[SchemaAllocation]) -> list[SchemaAllocationView]:
    views: list[SchemaAllocationView] = []
    for item in items:
        views.append(to_schema_allocation_view(item))
    return views


def sum_schema_allocation_view(view: SchemaAllocationView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_quantity = int(view.quantity)
    parsed_sequence = int(view.sequence_text)
    return float(parsed_duration_minutes) + float(parsed_quantity) + float(parsed_sequence)


def probe_schema_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("schema-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_schema_allocation(score: float) -> str:
    """Names the band a schema allocation score falls in."""
    if score < 73.1:
        return "watch"
    if score < 73.4:
        return "medium"
    if score < 79.1:
        return "ok"
    return "high"


def merge_schema_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_lenient_dead_letter_assignments_for_allocation(
    items: list[LenientDeadLetterAssignment],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_schema_allocations_from_assignment(items: list[LenientDeadLetterAssignment]) -> list[SchemaAllocation]:
    out: list[SchemaAllocation] = []
    for item in items:
        derived = new_schema_allocation(item.code + "-copy", item.label())
        out.append(derived)
    return out


def split_schema_allocation(item: SchemaAllocation) -> float:
    return fallback_dead_letter_tier_weight(4, True)
