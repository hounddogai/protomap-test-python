"""Manual domain snapshots: the record, its views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ManualDomainSnapshotStatus(StrEnum):
    """Where a manual domain snapshot is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualDomainSnapshot:
    """The record of a manual domain snapshot and its current status."""

    code: str
    name: str
    summary: str
    source: str
    minimum: float
    grace_days: int
    amount: float
    label: str
    status: ManualDomainSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualDomainSnapshotStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualDomainSnapshotStatus) -> bool:
        match self.status:
            case ManualDomainSnapshotStatus.OPEN:
                match next_:
                    case ManualDomainSnapshotStatus.IN_REVIEW | ManualDomainSnapshotStatus.RESOLVED:
                        return True
                return False
            case ManualDomainSnapshotStatus.IN_REVIEW:
                match next_:
                    case ManualDomainSnapshotStatus.RESOLVED:
                        return True
                return False
            case ManualDomainSnapshotStatus.RESOLVED:
                match next_:
                    case ManualDomainSnapshotStatus.ARCHIVED:
                        return True
                return False
            case ManualDomainSnapshotStatus.REOPENED:
                match next_:
                    case ManualDomainSnapshotStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualDomainSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual domain snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_exposure(self) -> float:
        return round(self.minimum - float(self.grace_days), 2)

    def copy(self) -> ManualDomainSnapshot:
        return ManualDomainSnapshot(
            code=self.code,
            name=self.name,
            summary=self.summary,
            source=self.source,
            minimum=self.minimum,
            grace_days=self.grace_days,
            amount=self.amount,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_manual_domain_snapshot(code: str, name: str) -> ManualDomainSnapshot:
    """Starts a manual domain snapshot in status open."""
    return ManualDomainSnapshot(
        code=code,
        name=name,
        summary="",
        source="",
        minimum=0.0,
        grace_days=0,
        amount=0.0,
        label="",
        status=ManualDomainSnapshotStatus.OPEN,
    )


@dataclass
class ManualDomainSnapshotView:
    """How screens and exports show a manual domain snapshot."""

    code_text: str
    name: str
    summary: str
    source_text: str
    minimum: str
    grace_days: str
    amount_text: str
    label: str
    status_label: str


def to_manual_domain_snapshot_view(item: ManualDomainSnapshot) -> ManualDomainSnapshotView:
    return ManualDomainSnapshotView(
        code_text=item.code,
        name=item.name,
        summary=item.summary,
        source_text=item.source,
        minimum=format(item.minimum, ".2f"),
        grace_days=str(item.grace_days),
        amount_text=format(item.amount, ".2f"),
        label=truncate(item.label, 40),
        status_label=f"{item.status}".upper(),
    )


def to_manual_domain_snapshot_views(items: list[ManualDomainSnapshot]) -> list[ManualDomainSnapshotView]:
    views: list[ManualDomainSnapshotView] = []
    for item in items:
        views.append(to_manual_domain_snapshot_view(item))
    return views


def sum_manual_domain_snapshot_view(view: ManualDomainSnapshotView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_grace_days = int(view.grace_days)
    parsed_amount = float(view.amount_text)
    return parsed_minimum + float(parsed_grace_days) + parsed_amount


def manual_domain_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 47464.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 47464.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_manual_domain_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-domain-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
