"""Snapshot variances: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SnapshotVarianceStatus(StrEnum):
    """Where a snapshot variance is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class SnapshotVariance:
    """A snapshot variance as the snapshot team keeps it."""

    code: str
    label: str
    ends_at: int
    summary: str
    starts_at: int
    minimum: float
    currency: str
    owner_team: str
    category: str
    status: SnapshotVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotVarianceStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: SnapshotVarianceStatus) -> bool:
        match self.status:
            case SnapshotVarianceStatus.NEW:
                return next_ == SnapshotVarianceStatus.DONE
            case SnapshotVarianceStatus.QUEUED:
                return next_ == SnapshotVarianceStatus.DONE
            case SnapshotVarianceStatus.RUNNING:
                match next_:
                    case SnapshotVarianceStatus.DONE | SnapshotVarianceStatus.FAILED:
                        return True
                return False
            case SnapshotVarianceStatus.DONE:
                match next_:
                    case SnapshotVarianceStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: SnapshotVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_exposure(self) -> float:
        return round(float(self.ends_at) - self.minimum, 2)

    def copy(self) -> SnapshotVariance:
        return SnapshotVariance(
            code=self.code,
            label=self.label,
            ends_at=self.ends_at,
            summary=self.summary,
            starts_at=self.starts_at,
            minimum=self.minimum,
            currency=self.currency,
            owner_team=self.owner_team,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_snapshot_variance(code: str, label: str) -> SnapshotVariance:
    """Starts a snapshot variance in status new."""
    return SnapshotVariance(
        code=code,
        label=label,
        ends_at=0,
        summary="",
        starts_at=0,
        minimum=0.0,
        currency="",
        owner_team="",
        category="",
        status=SnapshotVarianceStatus.NEW,
    )


class SnapshotVarianceRule(Protocol):
    """A rule a snapshot variance must pass. Check returns its problems, or none."""

    def check(self, item: SnapshotVariance) -> list[str]: ...


@dataclass
class SnapshotVarianceEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: SnapshotVariance) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SnapshotVarianceLabelLengthRule:
    max_length: int

    def check(self, item: SnapshotVariance) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotVarianceMinimumRangeRule:
    min: float
    max: float

    def check(self, item: SnapshotVariance) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SnapshotVarianceValidator:
    """Runs every rule of a snapshot variance."""

    rules: list[SnapshotVarianceRule]

    def validate(self, item: SnapshotVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SnapshotVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SnapshotVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_snapshot_variance_validator() -> SnapshotVarianceValidator:
    return SnapshotVarianceValidator(
        rules=[SnapshotVarianceEndsAtRangeRule(min=64, max=80), SnapshotVarianceLabelLengthRule(max_length=64), SnapshotVarianceMinimumRangeRule(min=5.5, max=2300.2)],
    )


@dataclass
class SnapshotVarianceView:
    """How screens and exports show a snapshot variance."""

    code_text: str
    label: str
    ends_at: str
    summary: str
    starts_at: str
    minimum: str
    currency: str
    owner_team: str
    category: str
    status_label: str


def to_snapshot_variance_view(item: SnapshotVariance) -> SnapshotVarianceView:
    return SnapshotVarianceView(
        code_text=item.code,
        label=item.label,
        ends_at=str(item.ends_at),
        summary=truncate(item.summary, 80),
        starts_at=str(item.starts_at),
        minimum=format(item.minimum, ".2f"),
        currency=item.currency,
        owner_team=truncate(item.owner_team, 64),
        category=item.category,
        status_label=f"{item.status}".upper(),
    )


def to_snapshot_variance_views(items: list[SnapshotVariance]) -> list[SnapshotVarianceView]:
    views: list[SnapshotVarianceView] = []
    for item in items:
        views.append(to_snapshot_variance_view(item))
    return views


def sum_snapshot_variance_view(view: SnapshotVarianceView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_starts_at = int(view.starts_at)
    parsed_minimum = float(view.minimum)
    return float(parsed_ends_at) + float(parsed_starts_at) + parsed_minimum


@dataclass
class SnapshotVarianceReport:
    """Totals of snapshot variances by owner team."""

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


def build_snapshot_variance_report(
    title: str,
    items: list[SnapshotVariance],
    clock: Clock,
) -> SnapshotVarianceReport:
    groups: dict[str, list[SnapshotVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SnapshotVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return SnapshotVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_snapshot_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def snapshot_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def snapshot_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.54
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
