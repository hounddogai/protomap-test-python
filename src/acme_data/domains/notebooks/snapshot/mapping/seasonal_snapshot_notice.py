"""Seasonal snapshot notices: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalSnapshotNoticeStatus(StrEnum):
    """Where a seasonal snapshot notice is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalSnapshotNotice:
    """The record of a seasonal snapshot notice and its current status."""

    code: str
    title: str
    sequence: int
    locale: str
    margin: float
    status: SeasonalSnapshotNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalSnapshotNoticeStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalSnapshotNoticeStatus) -> bool:
        match self.status:
            case SeasonalSnapshotNoticeStatus.PROPOSED:
                match next_:
                    case SeasonalSnapshotNoticeStatus.APPROVED | SeasonalSnapshotNoticeStatus.REJECTED:
                        return True
                return False
            case SeasonalSnapshotNoticeStatus.APPROVED:
                match next_:
                    case SeasonalSnapshotNoticeStatus.WITHDRAWN:
                        return True
                return False
            case SeasonalSnapshotNoticeStatus.REJECTED:
                return next_ == SeasonalSnapshotNoticeStatus.WITHDRAWN
        return False

    def move_to(self, next_: SeasonalSnapshotNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal snapshot notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'seasonal snapshot notice'} {self.code}"

    def adjusted_value(self) -> float:
        return round(self.margin - float(self.sequence), 2)

    def copy(self) -> SeasonalSnapshotNotice:
        return SeasonalSnapshotNotice(
            code=self.code,
            title=self.title,
            sequence=self.sequence,
            locale=self.locale,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_seasonal_snapshot_notice(code: str, title: str) -> SeasonalSnapshotNotice:
    """Starts a seasonal snapshot notice in status proposed."""
    return SeasonalSnapshotNotice(
        code=code,
        title=title,
        sequence=0,
        locale="",
        margin=0.0,
        status=SeasonalSnapshotNoticeStatus.PROPOSED,
    )


class SeasonalSnapshotNoticeRule(Protocol):
    """A rule a seasonal snapshot notice must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalSnapshotNotice) -> list[str]: ...


@dataclass
class SeasonalSnapshotNoticeAllowedCodeRule:
    allowed: list[str]

    def check(self, item: SeasonalSnapshotNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class SeasonalSnapshotNoticeRequiredCodeRule:
    message: str

    def check(self, item: SeasonalSnapshotNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalSnapshotNoticeSequenceRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalSnapshotNotice) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class SeasonalSnapshotNoticeValidator:
    """Runs every rule of a seasonal snapshot notice."""

    rules: list[SeasonalSnapshotNoticeRule]

    def validate(self, item: SeasonalSnapshotNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalSnapshotNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalSnapshotNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_snapshot_notice_validator() -> SeasonalSnapshotNoticeValidator:
    return SeasonalSnapshotNoticeValidator(
        rules=[SeasonalSnapshotNoticeAllowedCodeRule(allowed=["pending", "scheduled"]), SeasonalSnapshotNoticeRequiredCodeRule(message="seasonal snapshot notice needs this field"), SeasonalSnapshotNoticeSequenceRangeRule(min=120, max=255)],
    )


@dataclass
class SeasonalSnapshotNoticeReport:
    """Totals of seasonal snapshot notices by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_seasonal_snapshot_notice_report(
    title: str,
    items: list[SeasonalSnapshotNotice],
    clock: Clock,
) -> SeasonalSnapshotNoticeReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalSnapshotNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_snapshot_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.32
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_seasonal_snapshot_notice(score: float) -> str:
    """Names the band a seasonal snapshot notice score falls in."""
    if score < 6.1:
        return "critical"
    if score < 58.2:
        return "low"
    if score < 79.4:
        return "elevated"
    return "watch"
