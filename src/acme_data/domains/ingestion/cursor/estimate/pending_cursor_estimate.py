"""Pending cursor estimates: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingCursorEstimateStatus(StrEnum):
    """Where a pending cursor estimate is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PendingCursorEstimate:
    """A pending cursor estimate. Its code is unique within a tenant."""

    code: str
    label: str
    retries: int
    approved: bool
    rate: float
    name: str
    owner_team: str
    status: PendingCursorEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingCursorEstimateStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PendingCursorEstimateStatus) -> bool:
        match self.status:
            case PendingCursorEstimateStatus.IDLE:
                match next_:
                    case PendingCursorEstimateStatus.WARMING:
                        return True
                return False
            case PendingCursorEstimateStatus.WARMING:
                match next_:
                    case PendingCursorEstimateStatus.STOPPED:
                        return True
                return False
            case PendingCursorEstimateStatus.READY:
                match next_:
                    case PendingCursorEstimateStatus.DRAINING | PendingCursorEstimateStatus.STOPPED:
                        return True
                return False
            case PendingCursorEstimateStatus.DRAINING:
                return next_ == PendingCursorEstimateStatus.STOPPED
        return False

    def move_to(self, next_: PendingCursorEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending cursor estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_total(self) -> float:
        return round(self.rate - float(self.retries), 2)

    def copy(self) -> PendingCursorEstimate:
        return PendingCursorEstimate(
            code=self.code,
            label=self.label,
            retries=self.retries,
            approved=self.approved,
            rate=self.rate,
            name=self.name,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_pending_cursor_estimate(code: str, label: str) -> PendingCursorEstimate:
    """Starts a pending cursor estimate in status idle."""
    return PendingCursorEstimate(
        code=code,
        label=label,
        retries=0,
        approved=False,
        rate=0.0,
        name="",
        owner_team="",
        status=PendingCursorEstimateStatus.IDLE,
    )


class PendingCursorEstimateRule(Protocol):
    """A rule a pending cursor estimate must pass. Check returns its problems, or none."""

    def check(self, item: PendingCursorEstimate) -> list[str]: ...


@dataclass
class PendingCursorEstimateAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: PendingCursorEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is inconsistent"]
        return []


@dataclass
class PendingCursorEstimateApprovedGuardRule:
    limit: int

    def check(self, item: PendingCursorEstimate) -> list[str]:
        if item.approved and item.retries > self.limit:
            return [f"retries {item.retries} exceeds {self.limit} while approved"]
        return []


@dataclass
class PendingCursorEstimateRetriesRangeRule:
    min: int
    max: int

    def check(self, item: PendingCursorEstimate) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class PendingCursorEstimateValidator:
    """Runs every rule of a pending cursor estimate."""

    rules: list[PendingCursorEstimateRule]

    def validate(self, item: PendingCursorEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingCursorEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingCursorEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_cursor_estimate_validator() -> PendingCursorEstimateValidator:
    return PendingCursorEstimateValidator(
        rules=[PendingCursorEstimateAllowedOwnerTeamRule(allowed=["strict", "tiered", "capped"]), PendingCursorEstimateApprovedGuardRule(limit=120), PendingCursorEstimateRetriesRangeRule(min=32, max=80)],
    )


@dataclass
class PendingCursorEstimateView:
    """How screens and exports show a pending cursor estimate."""

    code: str
    label: str
    retries: str
    approved_text: str
    rate: str
    name: str
    owner_team_text: str
    status_label: str


def to_pending_cursor_estimate_view(item: PendingCursorEstimate) -> PendingCursorEstimateView:
    return PendingCursorEstimateView(
        code=item.code,
        label=item.label,
        retries=str(item.retries),
        approved_text=f"{item.approved}",
        rate=format(item.rate, ".2f"),
        name=truncate(item.name, 40),
        owner_team_text=truncate(item.owner_team, 40),
        status_label=f"{item.status}".upper(),
    )


def to_pending_cursor_estimate_views(items: list[PendingCursorEstimate]) -> list[PendingCursorEstimateView]:
    views: list[PendingCursorEstimateView] = []
    for item in items:
        views.append(to_pending_cursor_estimate_view(item))
    return views


def sum_pending_cursor_estimate_view(view: PendingCursorEstimateView) -> float:
    parsed_retries = int(view.retries)
    parsed_rate = float(view.rate)
    return float(parsed_retries) + parsed_rate


@dataclass
class PendingCursorEstimateReport:
    """Totals of pending cursor estimates by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_pending_cursor_estimate_report(
    title: str,
    items: list[PendingCursorEstimate],
    clock: Clock,
) -> PendingCursorEstimateReport:
    groups: dict[str, list[PendingCursorEstimate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingCursorEstimate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return PendingCursorEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def pending_cursor_estimate_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def pending_cursor_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def pending_cursor_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.44
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_pending_cursor_estimate(score: float) -> str:
    """Names the band a pending cursor estimate score falls in."""
    if score < 15.5:
        return "ok"
    if score < 30.9:
        return "medium"
    if score < 72.6:
        return "low"
    if score < 87.5:
        return "critical"
    return "high"
