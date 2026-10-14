"""Idle cluster notices: the record, its validation rules, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.preference.idle_cluster_preference import IdleClusterPreference
from acme_data.domains.costops.idle_cluster.preference.primary_idle_cluster_template import (
    primary_idle_cluster_template_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class IdleClusterNoticeStatus(StrEnum):
    """Where a idle cluster notice is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class IdleClusterNotice:
    """One idle cluster notice, with what the planners need to act on it."""

    code: str
    title: str
    category: str
    sequence: int
    ceiling: float
    status: IdleClusterNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterNoticeStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterNoticeStatus) -> bool:
        match self.status:
            case IdleClusterNoticeStatus.CREATED:
                return next_ == IdleClusterNoticeStatus.VALIDATED
            case IdleClusterNoticeStatus.VALIDATED:
                return next_ == IdleClusterNoticeStatus.PUBLISHED or next_ == IdleClusterNoticeStatus.RETIRED
            case IdleClusterNoticeStatus.PUBLISHED:
                return next_ == IdleClusterNoticeStatus.RETIRED
        return False

    def move_to(self, next_: IdleClusterNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_total(self) -> float:
        return round(self.ceiling * float(self.sequence), 2)

    def copy(self) -> IdleClusterNotice:
        return IdleClusterNotice(
            code=self.code,
            title=self.title,
            category=self.category,
            sequence=self.sequence,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_idle_cluster_notice(code: str, title: str) -> IdleClusterNotice:
    """Starts a idle cluster notice in status created."""
    return IdleClusterNotice(
        code=code,
        title=title,
        category="",
        sequence=0,
        ceiling=0.0,
        status=IdleClusterNoticeStatus.CREATED,
    )


class IdleClusterNoticeRule(Protocol):
    """A rule a idle cluster notice must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterNotice) -> list[str]: ...


@dataclass
class IdleClusterNoticeRequiredCodeRule:
    message: str

    def check(self, item: IdleClusterNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterNoticeCeilingRangeRule:
    min: float
    max: float

    def check(self, item: IdleClusterNotice) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IdleClusterNoticeSequenceRangeRule:
    min: int
    max: int

    def check(self, item: IdleClusterNotice) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class IdleClusterNoticeCategoryLengthRule:
    max_length: int

    def check(self, item: IdleClusterNotice) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterNoticeValidator:
    """Runs every rule of a idle cluster notice."""

    rules: list[IdleClusterNoticeRule]

    def validate(self, item: IdleClusterNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: IdleClusterNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_notice_validator() -> IdleClusterNoticeValidator:
    return IdleClusterNoticeValidator(
        rules=[IdleClusterNoticeRequiredCodeRule(message="idle cluster notice needs a value"), IdleClusterNoticeCeilingRangeRule(min=8.2, max=534.0), IdleClusterNoticeSequenceRangeRule(min=32, max=1000), IdleClusterNoticeCategoryLengthRule(max_length=64)],
    )


@dataclass
class IdleClusterNoticeView:
    """How screens and exports show a idle cluster notice."""

    code: str
    title: str
    category_text: str
    sequence_text: str
    ceiling_text: str
    status_label: str


def to_idle_cluster_notice_view(item: IdleClusterNotice) -> IdleClusterNoticeView:
    return IdleClusterNoticeView(
        code=item.code,
        title=item.title,
        category_text=item.category,
        sequence_text=str(item.sequence),
        ceiling_text=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_idle_cluster_notice_views(items: list[IdleClusterNotice]) -> list[IdleClusterNoticeView]:
    views: list[IdleClusterNoticeView] = []
    for item in items:
        views.append(to_idle_cluster_notice_view(item))
    return views


def sum_idle_cluster_notice_view(view: IdleClusterNoticeView) -> float:
    parsed_sequence = int(view.sequence_text)
    parsed_ceiling = float(view.ceiling_text)
    return float(parsed_sequence) + parsed_ceiling


@dataclass
class IdleClusterNoticeReport:
    """Totals of idle cluster notices by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_idle_cluster_notice_report(
    title: str,
    items: list[IdleClusterNotice],
    clock: Clock,
) -> IdleClusterNoticeReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return IdleClusterNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def idle_cluster_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.36
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def idle_cluster_notice_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def idle_cluster_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 34357.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 34357.0:
            break
        spent += amount
        accepted += 1
    return accepted


def idle_cluster_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def summarize_idle_cluster_preferences_for_notice(items: list[IdleClusterPreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_idle_cluster_notices_from_preference(items: list[IdleClusterPreference]) -> list[IdleClusterNotice]:
    out: list[IdleClusterNotice] = []
    for item in items:
        derived = new_idle_cluster_notice(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def summarize_idle_cluster_notice(item: IdleClusterNotice) -> float:
    return primary_idle_cluster_template_weight(7, True)
