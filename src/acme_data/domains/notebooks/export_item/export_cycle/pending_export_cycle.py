"""Pending export cycles: the record, its views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PendingExportCycleStatus(StrEnum):
    """Where a pending export cycle is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PendingExportCycle:
    """A pending export cycle as the export team keeps it."""

    code: str
    title: str
    updated_at: int
    reviewer: str
    minimum: float
    limit: int
    approved: bool
    contact_email: str
    schema_version: int
    status: PendingExportCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingExportCycleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PendingExportCycleStatus) -> bool:
        match self.status:
            case PendingExportCycleStatus.OPEN:
                return next_ == PendingExportCycleStatus.IN_REVIEW or next_ == PendingExportCycleStatus.REOPENED
            case PendingExportCycleStatus.IN_REVIEW:
                match next_:
                    case PendingExportCycleStatus.RESOLVED:
                        return True
                return False
            case PendingExportCycleStatus.RESOLVED:
                return next_ == PendingExportCycleStatus.REOPENED or next_ == PendingExportCycleStatus.ARCHIVED
            case PendingExportCycleStatus.REOPENED:
                return next_ == PendingExportCycleStatus.ARCHIVED
        return False

    def move_to(self, next_: PendingExportCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending export cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_value(self) -> float:
        return round(float(self.limit) - self.minimum, 2)

    def copy(self) -> PendingExportCycle:
        return PendingExportCycle(
            code=self.code,
            title=self.title,
            updated_at=self.updated_at,
            reviewer=self.reviewer,
            minimum=self.minimum,
            limit=self.limit,
            approved=self.approved,
            contact_email=self.contact_email,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_export_cycle(code: str, title: str) -> PendingExportCycle:
    """Starts a pending export cycle in status open."""
    return PendingExportCycle(
        code=code,
        title=title,
        updated_at=0,
        reviewer="",
        minimum=0.0,
        limit=0,
        approved=False,
        contact_email="",
        schema_version=0,
        status=PendingExportCycleStatus.OPEN,
    )


@dataclass
class PendingExportCycleView:
    """How screens and exports show a pending export cycle."""

    code_text: str
    title_text: str
    updated_at: str
    reviewer: str
    minimum: str
    limit: str
    approved: str
    contact_email: str
    schema_version: str
    status_label: str


def to_pending_export_cycle_view(item: PendingExportCycle) -> PendingExportCycleView:
    return PendingExportCycleView(
        code_text=truncate(item.code, 64),
        title_text=item.title,
        updated_at=str(item.updated_at),
        reviewer=truncate(item.reviewer, 80),
        minimum=format(item.minimum, ".2f"),
        limit=str(item.limit),
        approved=f"{item.approved}",
        contact_email=item.contact_email,
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_pending_export_cycle_views(items: list[PendingExportCycle]) -> list[PendingExportCycleView]:
    views: list[PendingExportCycleView] = []
    for item in items:
        views.append(to_pending_export_cycle_view(item))
    return views


def sum_pending_export_cycle_view(view: PendingExportCycleView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_minimum = float(view.minimum)
    parsed_limit = int(view.limit)
    return float(parsed_updated_at) + parsed_minimum + float(parsed_limit)


def probe_pending_export_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-export-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_pending_export_cycle(score: float) -> str:
    """Names the band a pending export cycle score falls in."""
    if score < 5.0:
        return "low"
    if score < 16.2:
        return "medium"
    if score < 41.4:
        return "ok"
    if score < 83.8:
        return "high"
    return "critical"


def pending_export_cycle_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def pending_export_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.04
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
