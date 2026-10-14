"""Analysis profiles: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AnalysisProfileStatus(StrEnum):
    """Where a analysis profile is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AnalysisProfile:
    """The record of a analysis profile and its current status."""

    code: str
    title: str
    channel: str
    grace_days: int
    locale: str
    status: AnalysisProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisProfileStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AnalysisProfileStatus) -> bool:
        match self.status:
            case AnalysisProfileStatus.DRAFT:
                match next_:
                    case AnalysisProfileStatus.ACTIVE:
                        return True
                return False
            case AnalysisProfileStatus.PENDING:
                return next_ == AnalysisProfileStatus.CLOSED
            case AnalysisProfileStatus.ACTIVE:
                return next_ == AnalysisProfileStatus.SUSPENDED
            case AnalysisProfileStatus.SUSPENDED:
                match next_:
                    case AnalysisProfileStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: AnalysisProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'analysis profile'} {self.code}"

    def measured_value(self) -> float:
        return float(self.grace_days)

    def copy(self) -> AnalysisProfile:
        return AnalysisProfile(
            code=self.code,
            title=self.title,
            channel=self.channel,
            grace_days=self.grace_days,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_analysis_profile(code: str, title: str) -> AnalysisProfile:
    """Starts a analysis profile in status draft."""
    return AnalysisProfile(
        code=code,
        title=title,
        channel="",
        grace_days=0,
        locale="",
        status=AnalysisProfileStatus.DRAFT,
    )


class AnalysisProfileRule(Protocol):
    """A rule a analysis profile must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisProfile) -> list[str]: ...


@dataclass
class AnalysisProfileGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: AnalysisProfile) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class AnalysisProfileLocaleLengthRule:
    max_length: int

    def check(self, item: AnalysisProfile) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisProfileAllowedChannelRule:
    allowed: list[str]

    def check(self, item: AnalysisProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is above maximum"]
        return []


@dataclass
class AnalysisProfileCodeLengthRule:
    max_length: int

    def check(self, item: AnalysisProfile) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisProfileRequiredLocaleRule:
    message: str

    def check(self, item: AnalysisProfile) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisProfileValidator:
    """Runs every rule of a analysis profile."""

    rules: list[AnalysisProfileRule]

    def validate(self, item: AnalysisProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AnalysisProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_profile_validator() -> AnalysisProfileValidator:
    return AnalysisProfileValidator(
        rules=[AnalysisProfileGraceDaysRangeRule(min=16, max=64), AnalysisProfileLocaleLengthRule(max_length=80), AnalysisProfileAllowedChannelRule(allowed=[]), AnalysisProfileCodeLengthRule(max_length=32), AnalysisProfileRequiredLocaleRule(message="analysis profile needs an entry")],
    )


@dataclass
class AnalysisProfileReport:
    """Totals of analysis profiles by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_analysis_profile_report(title: str, items: list[AnalysisProfile], clock: Clock) -> AnalysisProfileReport:
    groups: dict[str, list[AnalysisProfile]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AnalysisProfile] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return AnalysisProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def analysis_profile_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def analysis_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
