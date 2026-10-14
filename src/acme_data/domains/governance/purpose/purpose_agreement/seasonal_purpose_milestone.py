"""Seasonal purpose milestones: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalPurposeMilestoneStatus(StrEnum):
    """Where a seasonal purpose milestone is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class SeasonalPurposeMilestone:
    """A seasonal purpose milestone as the purpose team keeps it."""

    code: str
    label: str
    timezone: str
    source: str
    grace_days: int
    threshold: float
    status: SeasonalPurposeMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalPurposeMilestoneStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: SeasonalPurposeMilestoneStatus) -> bool:
        match self.status:
            case SeasonalPurposeMilestoneStatus.NEW:
                return next_ == SeasonalPurposeMilestoneStatus.RUNNING or next_ == SeasonalPurposeMilestoneStatus.FAILED
            case SeasonalPurposeMilestoneStatus.QUEUED:
                match next_:
                    case SeasonalPurposeMilestoneStatus.RUNNING | SeasonalPurposeMilestoneStatus.DONE:
                        return True
                return False
            case SeasonalPurposeMilestoneStatus.RUNNING:
                return next_ == SeasonalPurposeMilestoneStatus.DONE
            case SeasonalPurposeMilestoneStatus.DONE:
                match next_:
                    case SeasonalPurposeMilestoneStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalPurposeMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal purpose milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_load(self) -> float:
        return round(self.threshold * float(self.grace_days), 2)

    def copy(self) -> SeasonalPurposeMilestone:
        return SeasonalPurposeMilestone(
            code=self.code,
            label=self.label,
            timezone=self.timezone,
            source=self.source,
            grace_days=self.grace_days,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_seasonal_purpose_milestone(code: str, label: str) -> SeasonalPurposeMilestone:
    """Starts a seasonal purpose milestone in status new."""
    return SeasonalPurposeMilestone(
        code=code,
        label=label,
        timezone="",
        source="",
        grace_days=0,
        threshold=0.0,
        status=SeasonalPurposeMilestoneStatus.NEW,
    )


class SeasonalPurposeMilestoneRule(Protocol):
    """A rule a seasonal purpose milestone must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalPurposeMilestone) -> list[str]: ...


@dataclass
class SeasonalPurposeMilestoneSourceLengthRule:
    max_length: int

    def check(self, item: SeasonalPurposeMilestone) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalPurposeMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalPurposeMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalPurposeMilestoneRequiredTimezoneRule:
    message: str

    def check(self, item: SeasonalPurposeMilestone) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalPurposeMilestoneAllowedLabelRule:
    allowed: list[str]

    def check(self, item: SeasonalPurposeMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is blocked"]
        return []


@dataclass
class SeasonalPurposeMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalPurposeMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalPurposeMilestoneValidator:
    """Runs every rule of a seasonal purpose milestone."""

    rules: list[SeasonalPurposeMilestoneRule]

    def validate(self, item: SeasonalPurposeMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalPurposeMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalPurposeMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_purpose_milestone_validator() -> SeasonalPurposeMilestoneValidator:
    return SeasonalPurposeMilestoneValidator(
        rules=[SeasonalPurposeMilestoneSourceLengthRule(max_length=32), SeasonalPurposeMilestoneCodeLengthRule(max_length=16), SeasonalPurposeMilestoneRequiredTimezoneRule(message="seasonal purpose milestone needs an entry"), SeasonalPurposeMilestoneAllowedLabelRule(allowed=[]), SeasonalPurposeMilestoneCodePrefixRule(prefix="REF")],
    )


@dataclass
class SeasonalPurposeMilestoneView:
    """How screens and exports show a seasonal purpose milestone."""

    code: str
    label: str
    timezone: str
    source: str
    grace_days: str
    threshold_text: str
    status_label: str


def to_seasonal_purpose_milestone_view(item: SeasonalPurposeMilestone) -> SeasonalPurposeMilestoneView:
    return SeasonalPurposeMilestoneView(
        code=truncate(item.code, 120),
        label=truncate(item.label, 40),
        timezone=item.timezone,
        source=item.source,
        grace_days=str(item.grace_days),
        threshold_text=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_purpose_milestone_views(
    items: list[SeasonalPurposeMilestone],
) -> list[SeasonalPurposeMilestoneView]:
    views: list[SeasonalPurposeMilestoneView] = []
    for item in items:
        views.append(to_seasonal_purpose_milestone_view(item))
    return views


def sum_seasonal_purpose_milestone_view(view: SeasonalPurposeMilestoneView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_threshold = float(view.threshold_text)
    return float(parsed_grace_days) + parsed_threshold


@dataclass
class SeasonalPurposeMilestoneReport:
    """Totals of seasonal purpose milestones by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_seasonal_purpose_milestone_report(
    title: str,
    items: list[SeasonalPurposeMilestone],
    clock: Clock,
) -> SeasonalPurposeMilestoneReport:
    groups: dict[str, list[SeasonalPurposeMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalPurposeMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return SeasonalPurposeMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_purpose_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def seasonal_purpose_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 3994.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 3994.0:
            break
        spent += amount
        accepted += 1
    return accepted
