"""Expectation reservations: the record, its views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ExpectationReservationStatus(StrEnum):
    """Where a expectation reservation is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ExpectationReservation:
    """A expectation reservation as the expectation team keeps it."""

    code: str
    title: str
    starts_at: int
    attempts: int
    priority: int
    attributes: dict[str, str]
    budget: float
    segment: str
    ends_at: int
    minimum: float
    created_at: int
    status: ExpectationReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationReservationStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ExpectationReservationStatus) -> bool:
        match self.status:
            case ExpectationReservationStatus.OPEN:
                return next_ == ExpectationReservationStatus.RESOLVED or next_ == ExpectationReservationStatus.REOPENED
            case ExpectationReservationStatus.IN_REVIEW:
                return next_ == ExpectationReservationStatus.RESOLVED
            case ExpectationReservationStatus.RESOLVED:
                return next_ == ExpectationReservationStatus.REOPENED or next_ == ExpectationReservationStatus.ARCHIVED
            case ExpectationReservationStatus.REOPENED:
                return next_ == ExpectationReservationStatus.ARCHIVED
        return False

    def move_to(self, next_: ExpectationReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_load(self) -> float:
        return round(float(self.priority) - self.budget, 2)

    def copy(self) -> ExpectationReservation:
        return ExpectationReservation(
            code=self.code,
            title=self.title,
            starts_at=self.starts_at,
            attempts=self.attempts,
            priority=self.priority,
            attributes=self.attributes,
            budget=self.budget,
            segment=self.segment,
            ends_at=self.ends_at,
            minimum=self.minimum,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_expectation_reservation(code: str, title: str) -> ExpectationReservation:
    """Starts a expectation reservation in status open."""
    return ExpectationReservation(
        code=code,
        title=title,
        starts_at=0,
        attempts=0,
        priority=0,
        attributes={},
        budget=0.0,
        segment="",
        ends_at=0,
        minimum=0.0,
        created_at=0,
        status=ExpectationReservationStatus.OPEN,
    )


@dataclass
class ExpectationReservationView:
    """How screens and exports show a expectation reservation."""

    code: str
    title: str
    starts_at: str
    attempts_text: str
    priority: str
    budget_text: str
    segment: str
    ends_at: str
    minimum: str
    created_at: str
    status_label: str


def to_expectation_reservation_view(item: ExpectationReservation) -> ExpectationReservationView:
    return ExpectationReservationView(
        code=item.code,
        title=truncate(item.title, 64),
        starts_at=str(item.starts_at),
        attempts_text=str(item.attempts),
        priority=str(item.priority),
        budget_text=format(item.budget, ".2f"),
        segment=item.segment,
        ends_at=str(item.ends_at),
        minimum=format(item.minimum, ".2f"),
        created_at=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_expectation_reservation_views(items: list[ExpectationReservation]) -> list[ExpectationReservationView]:
    views: list[ExpectationReservationView] = []
    for item in items:
        views.append(to_expectation_reservation_view(item))
    return views


def sum_expectation_reservation_view(view: ExpectationReservationView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_attempts = int(view.attempts_text)
    parsed_priority = int(view.priority)
    return float(parsed_starts_at) + float(parsed_attempts) + float(parsed_priority)


@dataclass
class ExpectationReservationReport:
    """Totals of expectation reservations by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_expectation_reservation_report(
    title: str,
    items: list[ExpectationReservation],
    clock: Clock,
) -> ExpectationReservationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return ExpectationReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_expectation_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("expectation-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_expectation_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def expectation_reservation_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
