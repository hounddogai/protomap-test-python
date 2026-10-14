"""Retention notices: the record, its views, reports, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.governance.access_request.request_milestone.adaptive_access_request_notice import (
    adaptive_access_request_notice_weight,
)
from acme_data.domains.governance.access_request.request_milestone.lenient_access_request_milestone import (
    LenientAccessRequestMilestone,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RetentionNoticeStatus(StrEnum):
    """Where a retention notice is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RetentionNotice:
    """The record of a retention notice and its current status."""

    code: str
    name: str
    bytes_scanned: int
    window_days: int
    sequence: int
    timezone: str
    status: RetentionNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionNoticeStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RetentionNoticeStatus) -> bool:
        match self.status:
            case RetentionNoticeStatus.REQUESTED:
                return next_ == RetentionNoticeStatus.GRANTED or next_ == RetentionNoticeStatus.EXPIRED
            case RetentionNoticeStatus.GRANTED:
                return next_ == RetentionNoticeStatus.REVOKED or next_ == RetentionNoticeStatus.EXPIRED
            case RetentionNoticeStatus.REVOKED:
                return next_ == RetentionNoticeStatus.EXPIRED
        return False

    def move_to(self, next_: RetentionNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'retention notice'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.window_days) * float(self.bytes_scanned), 2)

    def copy(self) -> RetentionNotice:
        return RetentionNotice(
            code=self.code,
            name=self.name,
            bytes_scanned=self.bytes_scanned,
            window_days=self.window_days,
            sequence=self.sequence,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_retention_notice(code: str, name: str) -> RetentionNotice:
    """Starts a retention notice in status requested."""
    return RetentionNotice(
        code=code,
        name=name,
        bytes_scanned=0,
        window_days=0,
        sequence=0,
        timezone="",
        status=RetentionNoticeStatus.REQUESTED,
    )


@dataclass
class RetentionNoticeView:
    """How screens and exports show a retention notice."""

    code: str
    name: str
    bytes_scanned: str
    window_days: str
    sequence_text: str
    timezone_text: str
    status_label: str


def to_retention_notice_view(item: RetentionNotice) -> RetentionNoticeView:
    return RetentionNoticeView(
        code=item.code,
        name=truncate(item.name, 64),
        bytes_scanned=str(item.bytes_scanned),
        window_days=str(item.window_days),
        sequence_text=str(item.sequence),
        timezone_text=truncate(item.timezone, 120),
        status_label=f"{item.status}".upper(),
    )


def to_retention_notice_views(items: list[RetentionNotice]) -> list[RetentionNoticeView]:
    views: list[RetentionNoticeView] = []
    for item in items:
        views.append(to_retention_notice_view(item))
    return views


def sum_retention_notice_view(view: RetentionNoticeView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_window_days = int(view.window_days)
    parsed_sequence = int(view.sequence_text)
    return float(parsed_bytes_scanned) + float(parsed_window_days) + float(parsed_sequence)


@dataclass
class RetentionNoticeReport:
    """Totals of retention notices by name."""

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


def build_retention_notice_report(title: str, items: list[RetentionNotice], clock: Clock) -> RetentionNoticeReport:
    groups: dict[str, list[RetentionNotice]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RetentionNotice] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return RetentionNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_retention_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("retention-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def retention_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.36
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def retention_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def retention_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 83295.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 83295.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_lenient_access_request_milestones_for_notice(
    items: list[LenientAccessRequestMilestone],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_retention_notices_from_milestone(items: list[LenientAccessRequestMilestone]) -> list[RetentionNotice]:
    out: list[RetentionNotice] = []
    for item in items:
        derived = new_retention_notice(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def apply_retention_notice(item: RetentionNotice) -> float:
    return adaptive_access_request_notice_weight(7, True)
