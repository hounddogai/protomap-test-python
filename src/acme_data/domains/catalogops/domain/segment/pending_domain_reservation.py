"""Pending domain reservations: the record, its reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingDomainReservationStatus(StrEnum):
    """Where a pending domain reservation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingDomainReservation:
    """The record of a pending domain reservation and its current status."""

    code: str
    name: str
    rate: float
    attributes: dict[str, str]
    updated_at: int
    status: PendingDomainReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingDomainReservationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingDomainReservationStatus) -> bool:
        match self.status:
            case PendingDomainReservationStatus.DRAFT:
                return next_ == PendingDomainReservationStatus.PENDING or next_ == PendingDomainReservationStatus.SUSPENDED
            case PendingDomainReservationStatus.PENDING:
                match next_:
                    case PendingDomainReservationStatus.SUSPENDED | PendingDomainReservationStatus.CLOSED:
                        return True
                return False
            case PendingDomainReservationStatus.ACTIVE:
                return next_ == PendingDomainReservationStatus.SUSPENDED or next_ == PendingDomainReservationStatus.CLOSED
            case PendingDomainReservationStatus.SUSPENDED:
                return next_ == PendingDomainReservationStatus.CLOSED
        return False

    def move_to(self, next_: PendingDomainReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending domain reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_total(self) -> float:
        return round(float(self.updated_at) - self.rate, 2)

    def copy(self) -> PendingDomainReservation:
        return PendingDomainReservation(
            code=self.code,
            name=self.name,
            rate=self.rate,
            attributes=self.attributes,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_domain_reservation(code: str, name: str) -> PendingDomainReservation:
    """Starts a pending domain reservation in status draft."""
    return PendingDomainReservation(
        code=code,
        name=name,
        rate=0.0,
        attributes={},
        updated_at=0,
        status=PendingDomainReservationStatus.DRAFT,
    )


@dataclass
class PendingDomainReservationReport:
    """Totals of pending domain reservations by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_pending_domain_reservation_report(
    title: str,
    items: list[PendingDomainReservation],
    clock: Clock,
) -> PendingDomainReservationReport:
    groups: dict[str, list[PendingDomainReservation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingDomainReservation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return PendingDomainReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def pending_domain_reservation_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_pending_domain_reservation(score: float) -> str:
    """Names the band a pending domain reservation score falls in."""
    if score < 8.2:
        return "low"
    if score < 63.3:
        return "critical"
    if score < 65.6:
        return "ok"
    if score < 89.1:
        return "minimal"
    return "elevated"
