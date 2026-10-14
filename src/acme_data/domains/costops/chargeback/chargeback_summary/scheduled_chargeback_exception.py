"""Scheduled chargeback exceptions: the record, its views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledChargebackExceptionStatus(StrEnum):
    """Where a scheduled chargeback exception is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ScheduledChargebackException:
    """A scheduled chargeback exception. Its code is unique within a tenant."""

    code: str
    label: str
    category: str
    grace_days: int
    accuracy: float
    status: ScheduledChargebackExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledChargebackExceptionStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ScheduledChargebackExceptionStatus) -> bool:
        match self.status:
            case ScheduledChargebackExceptionStatus.IDLE:
                match next_:
                    case ScheduledChargebackExceptionStatus.READY:
                        return True
                return False
            case ScheduledChargebackExceptionStatus.WARMING:
                return next_ == ScheduledChargebackExceptionStatus.READY
            case ScheduledChargebackExceptionStatus.READY:
                match next_:
                    case ScheduledChargebackExceptionStatus.DRAINING | ScheduledChargebackExceptionStatus.STOPPED:
                        return True
                return False
            case ScheduledChargebackExceptionStatus.DRAINING:
                return next_ == ScheduledChargebackExceptionStatus.STOPPED
        return False

    def move_to(self, next_: ScheduledChargebackExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled chargeback exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_volume(self) -> float:
        return round(float(self.grace_days) - self.accuracy, 2)

    def copy(self) -> ScheduledChargebackException:
        return ScheduledChargebackException(
            code=self.code,
            label=self.label,
            category=self.category,
            grace_days=self.grace_days,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_scheduled_chargeback_exception(code: str, label: str) -> ScheduledChargebackException:
    """Starts a scheduled chargeback exception in status idle."""
    return ScheduledChargebackException(
        code=code,
        label=label,
        category="",
        grace_days=0,
        accuracy=0.0,
        status=ScheduledChargebackExceptionStatus.IDLE,
    )


@dataclass
class ScheduledChargebackExceptionView:
    """How screens and exports show a scheduled chargeback exception."""

    code: str
    label_text: str
    category: str
    grace_days: str
    accuracy: str
    status_label: str


def to_scheduled_chargeback_exception_view(item: ScheduledChargebackException) -> ScheduledChargebackExceptionView:
    return ScheduledChargebackExceptionView(
        code=item.code,
        label_text=item.label,
        category=truncate(item.category, 120),
        grace_days=str(item.grace_days),
        accuracy=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_chargeback_exception_views(
    items: list[ScheduledChargebackException],
) -> list[ScheduledChargebackExceptionView]:
    views: list[ScheduledChargebackExceptionView] = []
    for item in items:
        views.append(to_scheduled_chargeback_exception_view(item))
    return views


def sum_scheduled_chargeback_exception_view(view: ScheduledChargebackExceptionView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_accuracy = float(view.accuracy)
    return float(parsed_grace_days) + parsed_accuracy


@dataclass
class ScheduledChargebackExceptionReport:
    """Totals of scheduled chargeback exceptions by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_scheduled_chargeback_exception_report(
    title: str,
    items: list[ScheduledChargebackException],
    clock: Clock,
) -> ScheduledChargebackExceptionReport:
    groups: dict[str, list[ScheduledChargebackException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledChargebackException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return ScheduledChargebackExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_chargeback_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.73
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_scheduled_chargeback_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_scheduled_chargeback_exception(score: float) -> str:
    """Names the band a scheduled chargeback exception score falls in."""
    if score < 19.2:
        return "watch"
    if score < 51.7:
        return "low"
    if score < 53.1:
        return "critical"
    return "high"


def scheduled_chargeback_exception_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
