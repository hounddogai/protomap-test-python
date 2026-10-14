"""Pending chargeback notices: the record, its views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingChargebackNoticeStatus(StrEnum):
    """Where a pending chargeback notice is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingChargebackNotice:
    """A pending chargeback notice. Its code is unique within a tenant."""

    code: str
    name: str
    grace_days: int
    discount: float
    timezone: str
    tags: list[str]
    status: PendingChargebackNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingChargebackNoticeStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingChargebackNoticeStatus) -> bool:
        match self.status:
            case PendingChargebackNoticeStatus.PLANNED:
                match next_:
                    case PendingChargebackNoticeStatus.CANCELLED:
                        return True
                return False
            case PendingChargebackNoticeStatus.SCHEDULED:
                return next_ == PendingChargebackNoticeStatus.IN_PROGRESS or next_ == PendingChargebackNoticeStatus.COMPLETED
            case PendingChargebackNoticeStatus.IN_PROGRESS:
                match next_:
                    case PendingChargebackNoticeStatus.CANCELLED:
                        return True
                return False
            case PendingChargebackNoticeStatus.COMPLETED:
                return next_ == PendingChargebackNoticeStatus.CANCELLED
        return False

    def move_to(self, next_: PendingChargebackNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending chargeback notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_load(self) -> float:
        return round(float(self.grace_days) * self.discount, 2)

    def copy(self) -> PendingChargebackNotice:
        return PendingChargebackNotice(
            code=self.code,
            name=self.name,
            grace_days=self.grace_days,
            discount=self.discount,
            timezone=self.timezone,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_chargeback_notice(code: str, name: str) -> PendingChargebackNotice:
    """Starts a pending chargeback notice in status planned."""
    return PendingChargebackNotice(
        code=code,
        name=name,
        grace_days=0,
        discount=0.0,
        timezone="",
        tags=[],
        status=PendingChargebackNoticeStatus.PLANNED,
    )


@dataclass
class PendingChargebackNoticeView:
    """How screens and exports show a pending chargeback notice."""

    code: str
    name: str
    grace_days: str
    discount: str
    timezone: str
    status_label: str


def to_pending_chargeback_notice_view(item: PendingChargebackNotice) -> PendingChargebackNoticeView:
    return PendingChargebackNoticeView(
        code=item.code,
        name=item.name,
        grace_days=str(item.grace_days),
        discount=format(item.discount, ".2f"),
        timezone=truncate(item.timezone, 64),
        status_label=f"{item.status}".upper(),
    )


def to_pending_chargeback_notice_views(items: list[PendingChargebackNotice]) -> list[PendingChargebackNoticeView]:
    views: list[PendingChargebackNoticeView] = []
    for item in items:
        views.append(to_pending_chargeback_notice_view(item))
    return views


def sum_pending_chargeback_notice_view(view: PendingChargebackNoticeView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_discount = float(view.discount)
    return float(parsed_grace_days) + parsed_discount


@dataclass
class PendingChargebackNoticeReport:
    """Totals of pending chargeback notices by name."""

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


def build_pending_chargeback_notice_report(
    title: str,
    items: list[PendingChargebackNotice],
    clock: Clock,
) -> PendingChargebackNoticeReport:
    groups: dict[str, list[PendingChargebackNotice]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingChargebackNotice] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return PendingChargebackNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def pending_chargeback_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 69063.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 69063.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_pending_chargeback_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def pending_chargeback_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def pending_chargeback_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.68
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
