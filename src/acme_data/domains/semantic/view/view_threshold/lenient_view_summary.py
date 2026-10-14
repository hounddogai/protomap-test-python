"""Lenient view summaries: the record, its reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientViewSummaryStatus(StrEnum):
    """Where a lenient view summary is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LenientViewSummary:
    """A lenient view summary. Its code is unique within a tenant."""

    code: str
    title: str
    batch_size: int
    visible: bool
    reviewer: str
    ceiling: float
    weight: float
    amount: float
    contact_email: str
    tags: list[str]
    status: LenientViewSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientViewSummaryStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LenientViewSummaryStatus) -> bool:
        match self.status:
            case LenientViewSummaryStatus.IDLE:
                match next_:
                    case LenientViewSummaryStatus.WARMING | LenientViewSummaryStatus.DRAINING:
                        return True
                return False
            case LenientViewSummaryStatus.WARMING:
                match next_:
                    case LenientViewSummaryStatus.DRAINING:
                        return True
                return False
            case LenientViewSummaryStatus.READY:
                return next_ == LenientViewSummaryStatus.DRAINING or next_ == LenientViewSummaryStatus.STOPPED
            case LenientViewSummaryStatus.DRAINING:
                match next_:
                    case LenientViewSummaryStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientViewSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient view summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_exposure(self) -> float:
        return round(float(self.batch_size) - self.weight, 2)

    def copy(self) -> LenientViewSummary:
        return LenientViewSummary(
            code=self.code,
            title=self.title,
            batch_size=self.batch_size,
            visible=self.visible,
            reviewer=self.reviewer,
            ceiling=self.ceiling,
            weight=self.weight,
            amount=self.amount,
            contact_email=self.contact_email,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_lenient_view_summary(code: str, title: str) -> LenientViewSummary:
    """Starts a lenient view summary in status idle."""
    return LenientViewSummary(
        code=code,
        title=title,
        batch_size=0,
        visible=False,
        reviewer="",
        ceiling=0.0,
        weight=0.0,
        amount=0.0,
        contact_email="",
        tags=[],
        status=LenientViewSummaryStatus.IDLE,
    )


@dataclass
class LenientViewSummaryReport:
    """Totals of lenient view summaries by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_lenient_view_summary_report(
    title: str,
    items: list[LenientViewSummary],
    clock: Clock,
) -> LenientViewSummaryReport:
    groups: dict[str, list[LenientViewSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientViewSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return LenientViewSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_lenient_view_summary(score: float) -> str:
    """Names the band a lenient view summary score falls in."""
    if score < 64.5:
        return "critical"
    if score < 77.3:
        return "high"
    if score < 87.9:
        return "watch"
    if score < 95.6:
        return "medium"
    return "ok"


def probe_lenient_view_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-view-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_lenient_view_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_view_summary_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
