"""Tiered cell run quotas: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredCellRunQuotaStatus(StrEnum):
    """Where a tiered cell run quota is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TieredCellRunQuota:
    """The record of a tiered cell run quota and its current status."""

    code: str
    title: str
    weight: float
    margin: float
    expires_at: int
    ceiling: float
    status: TieredCellRunQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredCellRunQuotaStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TieredCellRunQuotaStatus) -> bool:
        match self.status:
            case TieredCellRunQuotaStatus.DRAFT:
                return next_ == TieredCellRunQuotaStatus.CLOSED
            case TieredCellRunQuotaStatus.PENDING:
                return next_ == TieredCellRunQuotaStatus.SUSPENDED or next_ == TieredCellRunQuotaStatus.CLOSED
            case TieredCellRunQuotaStatus.ACTIVE:
                return next_ == TieredCellRunQuotaStatus.SUSPENDED
            case TieredCellRunQuotaStatus.SUSPENDED:
                match next_:
                    case TieredCellRunQuotaStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredCellRunQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered cell run quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'tiered cell run quota'} {self.code}"

    def projected_volume(self) -> float:
        return round(self.margin - float(self.expires_at), 2)

    def copy(self) -> TieredCellRunQuota:
        return TieredCellRunQuota(
            code=self.code,
            title=self.title,
            weight=self.weight,
            margin=self.margin,
            expires_at=self.expires_at,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_cell_run_quota(code: str, title: str) -> TieredCellRunQuota:
    """Starts a tiered cell run quota in status draft."""
    return TieredCellRunQuota(
        code=code,
        title=title,
        weight=0.0,
        margin=0.0,
        expires_at=0,
        ceiling=0.0,
        status=TieredCellRunQuotaStatus.DRAFT,
    )


class TieredCellRunQuotaRule(Protocol):
    """A rule a tiered cell run quota must pass. Check returns its problems, or none."""

    def check(self, item: TieredCellRunQuota) -> list[str]: ...


@dataclass
class TieredCellRunQuotaExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: TieredCellRunQuota) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class TieredCellRunQuotaAllowedTitleRule:
    allowed: list[str]

    def check(self, item: TieredCellRunQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is stale"]
        return []


@dataclass
class TieredCellRunQuotaRequiredCodeRule:
    message: str

    def check(self, item: TieredCellRunQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredCellRunQuotaValidator:
    """Runs every rule of a tiered cell run quota."""

    rules: list[TieredCellRunQuotaRule]

    def validate(self, item: TieredCellRunQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredCellRunQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredCellRunQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_cell_run_quota_validator() -> TieredCellRunQuotaValidator:
    return TieredCellRunQuotaValidator(
        rules=[TieredCellRunQuotaExpiresAtRangeRule(min=16, max=255), TieredCellRunQuotaAllowedTitleRule(allowed=[]), TieredCellRunQuotaRequiredCodeRule(message="tiered cell run quota needs a value")],
    )


@dataclass
class TieredCellRunQuotaView:
    """How screens and exports show a tiered cell run quota."""

    code: str
    title: str
    weight: str
    margin: str
    expires_at: str
    ceiling: str
    status_label: str


def to_tiered_cell_run_quota_view(item: TieredCellRunQuota) -> TieredCellRunQuotaView:
    return TieredCellRunQuotaView(
        code=item.code,
        title=item.title,
        weight=format(item.weight, ".2f"),
        margin=format(item.margin, ".2f"),
        expires_at=str(item.expires_at),
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_cell_run_quota_views(items: list[TieredCellRunQuota]) -> list[TieredCellRunQuotaView]:
    views: list[TieredCellRunQuotaView] = []
    for item in items:
        views.append(to_tiered_cell_run_quota_view(item))
    return views


def sum_tiered_cell_run_quota_view(view: TieredCellRunQuotaView) -> float:
    parsed_weight = float(view.weight)
    parsed_margin = float(view.margin)
    parsed_expires_at = int(view.expires_at)
    return parsed_weight + parsed_margin + float(parsed_expires_at)


@dataclass
class TieredCellRunQuotaReport:
    """Totals of tiered cell run quotas by title."""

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


def build_tiered_cell_run_quota_report(
    title: str,
    items: list[TieredCellRunQuota],
    clock: Clock,
) -> TieredCellRunQuotaReport:
    groups: dict[str, list[TieredCellRunQuota]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredCellRunQuota] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return TieredCellRunQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_tiered_cell_run_quota_code(code: str) -> str:
    """Puts a tiered cell run quota code in its canonical TCRQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TCRQ-"):
        return clean
    return f"TCRQ-{clean.replace(' ', '-')}"


def merge_tiered_cell_run_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_cell_run_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.87
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def tiered_cell_run_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
