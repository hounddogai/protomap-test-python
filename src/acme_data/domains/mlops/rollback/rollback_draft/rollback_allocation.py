"""Rollback allocations: the record, its views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class RollbackAllocationStatus(StrEnum):
    """Where a rollback allocation is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollbackAllocation:
    """A rollback allocation as the rollback team keeps it."""

    code: str
    title: str
    quantity: int
    attributes: dict[str, str]
    ceiling: float
    status: RollbackAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackAllocationStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollbackAllocationStatus) -> bool:
        match self.status:
            case RollbackAllocationStatus.PROPOSED:
                match next_:
                    case RollbackAllocationStatus.WITHDRAWN:
                        return True
                return False
            case RollbackAllocationStatus.APPROVED:
                return next_ == RollbackAllocationStatus.WITHDRAWN
            case RollbackAllocationStatus.REJECTED:
                return next_ == RollbackAllocationStatus.WITHDRAWN
        return False

    def move_to(self, next_: RollbackAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'rollback allocation'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_value(self) -> float:
        return round(float(self.quantity) + self.ceiling, 2)

    def copy(self) -> RollbackAllocation:
        return RollbackAllocation(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            attributes=self.attributes,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rollback_allocation(code: str, title: str) -> RollbackAllocation:
    """Starts a rollback allocation in status proposed."""
    return RollbackAllocation(
        code=code,
        title=title,
        quantity=0,
        attributes={},
        ceiling=0.0,
        status=RollbackAllocationStatus.PROPOSED,
    )


@dataclass
class RollbackAllocationView:
    """How screens and exports show a rollback allocation."""

    code: str
    title: str
    quantity_text: str
    ceiling: str
    status_label: str


def to_rollback_allocation_view(item: RollbackAllocation) -> RollbackAllocationView:
    return RollbackAllocationView(
        code=item.code,
        title=truncate(item.title, 80),
        quantity_text=str(item.quantity),
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rollback_allocation_views(items: list[RollbackAllocation]) -> list[RollbackAllocationView]:
    views: list[RollbackAllocationView] = []
    for item in items:
        views.append(to_rollback_allocation_view(item))
    return views


def sum_rollback_allocation_view(view: RollbackAllocationView) -> float:
    parsed_quantity = int(view.quantity_text)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_quantity) + parsed_ceiling


def rollback_allocation_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_rollback_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
