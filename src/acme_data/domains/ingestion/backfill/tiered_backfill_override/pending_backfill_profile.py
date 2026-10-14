"""Pending backfill profiles: the record, its reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingBackfillProfileStatus(StrEnum):
    """Where a pending backfill profile is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingBackfillProfile:
    """A pending backfill profile. Its code is unique within a tenant."""

    code: str
    label: str
    quantity: int
    description: str
    attempts: int
    freshness_hours: int
    phone: str
    unit: str
    status: PendingBackfillProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingBackfillProfileStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingBackfillProfileStatus) -> bool:
        match self.status:
            case PendingBackfillProfileStatus.PLANNED:
                return next_ == PendingBackfillProfileStatus.IN_PROGRESS or next_ == PendingBackfillProfileStatus.COMPLETED
            case PendingBackfillProfileStatus.SCHEDULED:
                match next_:
                    case PendingBackfillProfileStatus.CANCELLED:
                        return True
                return False
            case PendingBackfillProfileStatus.IN_PROGRESS:
                return next_ == PendingBackfillProfileStatus.COMPLETED
            case PendingBackfillProfileStatus.COMPLETED:
                match next_:
                    case PendingBackfillProfileStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingBackfillProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending backfill profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_total(self) -> float:
        return round(float(self.freshness_hours) * float(self.attempts), 2)

    def copy(self) -> PendingBackfillProfile:
        return PendingBackfillProfile(
            code=self.code,
            label=self.label,
            quantity=self.quantity,
            description=self.description,
            attempts=self.attempts,
            freshness_hours=self.freshness_hours,
            phone=self.phone,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_pending_backfill_profile(code: str, label: str) -> PendingBackfillProfile:
    """Starts a pending backfill profile in status planned."""
    return PendingBackfillProfile(
        code=code,
        label=label,
        quantity=0,
        description="",
        attempts=0,
        freshness_hours=0,
        phone="",
        unit="",
        status=PendingBackfillProfileStatus.PLANNED,
    )


@dataclass
class PendingBackfillProfileReport:
    """Totals of pending backfill profiles by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_pending_backfill_profile_report(
    title: str,
    items: list[PendingBackfillProfile],
    clock: Clock,
) -> PendingBackfillProfileReport:
    groups: dict[str, list[PendingBackfillProfile]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingBackfillProfile] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return PendingBackfillProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_pending_backfill_profile(score: float) -> str:
    """Names the band a pending backfill profile score falls in."""
    if score < 6.4:
        return "elevated"
    if score < 79.7:
        return "ok"
    return "low"


def probe_pending_backfill_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-backfill-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_backfill_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 41636.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 41636.0:
            break
        spent += amount
        accepted += 1
    return accepted
