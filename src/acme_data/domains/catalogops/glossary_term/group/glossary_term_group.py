"""Glossary term groups: the record, its views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlossaryTermGroupStatus(StrEnum):
    """Where a glossary term group is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlossaryTermGroup:
    """A glossary term group. Its code is unique within a tenant."""

    code: str
    label: str
    starts_at: int
    region: str
    partition: str
    freshness_hours: int
    status: GlossaryTermGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermGroupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermGroupStatus) -> bool:
        match self.status:
            case GlossaryTermGroupStatus.REQUESTED:
                return next_ == GlossaryTermGroupStatus.GRANTED or next_ == GlossaryTermGroupStatus.REVOKED
            case GlossaryTermGroupStatus.GRANTED:
                return next_ == GlossaryTermGroupStatus.REVOKED or next_ == GlossaryTermGroupStatus.EXPIRED
            case GlossaryTermGroupStatus.REVOKED:
                return next_ == GlossaryTermGroupStatus.EXPIRED
        return False

    def move_to(self, next_: GlossaryTermGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_load(self) -> float:
        return round(float(self.starts_at) - float(self.freshness_hours), 2)

    def copy(self) -> GlossaryTermGroup:
        return GlossaryTermGroup(
            code=self.code,
            label=self.label,
            starts_at=self.starts_at,
            region=self.region,
            partition=self.partition,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_glossary_term_group(code: str, label: str) -> GlossaryTermGroup:
    """Starts a glossary term group in status requested."""
    return GlossaryTermGroup(
        code=code,
        label=label,
        starts_at=0,
        region="",
        partition="",
        freshness_hours=0,
        status=GlossaryTermGroupStatus.REQUESTED,
    )


@dataclass
class GlossaryTermGroupView:
    """How screens and exports show a glossary term group."""

    code: str
    label: str
    starts_at: str
    region_text: str
    partition: str
    freshness_hours: str
    status_label: str


def to_glossary_term_group_view(item: GlossaryTermGroup) -> GlossaryTermGroupView:
    return GlossaryTermGroupView(
        code=item.code,
        label=item.label,
        starts_at=str(item.starts_at),
        region_text=item.region,
        partition=item.partition,
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_glossary_term_group_views(items: list[GlossaryTermGroup]) -> list[GlossaryTermGroupView]:
    views: list[GlossaryTermGroupView] = []
    for item in items:
        views.append(to_glossary_term_group_view(item))
    return views


def sum_glossary_term_group_view(view: GlossaryTermGroupView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_starts_at) + float(parsed_freshness_hours)


@dataclass
class GlossaryTermGroupReport:
    """Totals of glossary term groups by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_glossary_term_group_report(
    title: str,
    items: list[GlossaryTermGroup],
    clock: Clock,
) -> GlossaryTermGroupReport:
    groups: dict[str, list[GlossaryTermGroup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlossaryTermGroup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return GlossaryTermGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_glossary_term_group(score: float) -> str:
    """Names the band a glossary term group score falls in."""
    if score < 29.5:
        return "ok"
    if score < 97.7:
        return "watch"
    return "minimal"


def glossary_term_group_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_glossary_term_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("glossary-term-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def glossary_term_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.0
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
