"""Idle cluster tiers: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class IdleClusterTierStatus(StrEnum):
    """Where a idle cluster tier is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class IdleClusterTier:
    """A idle cluster tier as the idle cluster team keeps it."""

    code: str
    label: str
    row_count: int
    null_ratio: float
    freshness_hours: int
    owner_team: str
    status: IdleClusterTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterTierStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterTierStatus) -> bool:
        match self.status:
            case IdleClusterTierStatus.CREATED:
                return next_ == IdleClusterTierStatus.PUBLISHED
            case IdleClusterTierStatus.VALIDATED:
                return next_ == IdleClusterTierStatus.PUBLISHED
            case IdleClusterTierStatus.PUBLISHED:
                return next_ == IdleClusterTierStatus.RETIRED
        return False

    def move_to(self, next_: IdleClusterTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_load(self) -> float:
        return round(float(self.row_count) - self.null_ratio, 2)

    def copy(self) -> IdleClusterTier:
        return IdleClusterTier(
            code=self.code,
            label=self.label,
            row_count=self.row_count,
            null_ratio=self.null_ratio,
            freshness_hours=self.freshness_hours,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_idle_cluster_tier(code: str, label: str) -> IdleClusterTier:
    """Starts a idle cluster tier in status created."""
    return IdleClusterTier(
        code=code,
        label=label,
        row_count=0,
        null_ratio=0.0,
        freshness_hours=0,
        owner_team="",
        status=IdleClusterTierStatus.CREATED,
    )


class IdleClusterTierRule(Protocol):
    """A rule a idle cluster tier must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterTier) -> list[str]: ...


@dataclass
class IdleClusterTierRowCountRangeRule:
    min: int
    max: int

    def check(self, item: IdleClusterTier) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IdleClusterTierCodePrefixRule:
    prefix: str

    def check(self, item: IdleClusterTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class IdleClusterTierRequiredCodeRule:
    message: str

    def check(self, item: IdleClusterTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterTierValidator:
    """Runs every rule of a idle cluster tier."""

    rules: list[IdleClusterTierRule]

    def validate(self, item: IdleClusterTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: IdleClusterTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_tier_validator() -> IdleClusterTierValidator:
    return IdleClusterTierValidator(
        rules=[IdleClusterTierRowCountRangeRule(min=16, max=32), IdleClusterTierCodePrefixRule(prefix="OPS"), IdleClusterTierRequiredCodeRule(message="idle cluster tier needs a value")],
    )


@dataclass
class IdleClusterTierView:
    """How screens and exports show a idle cluster tier."""

    code: str
    label_text: str
    row_count_text: str
    null_ratio_text: str
    freshness_hours_text: str
    owner_team: str
    status_label: str


def to_idle_cluster_tier_view(item: IdleClusterTier) -> IdleClusterTierView:
    return IdleClusterTierView(
        code=item.code,
        label_text=item.label,
        row_count_text=str(item.row_count),
        null_ratio_text=format(item.null_ratio, ".2f"),
        freshness_hours_text=str(item.freshness_hours),
        owner_team=truncate(item.owner_team, 40),
        status_label=f"{item.status}".upper(),
    )


def to_idle_cluster_tier_views(items: list[IdleClusterTier]) -> list[IdleClusterTierView]:
    views: list[IdleClusterTierView] = []
    for item in items:
        views.append(to_idle_cluster_tier_view(item))
    return views


def sum_idle_cluster_tier_view(view: IdleClusterTierView) -> float:
    parsed_row_count = int(view.row_count_text)
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_freshness_hours = int(view.freshness_hours_text)
    return float(parsed_row_count) + parsed_null_ratio + float(parsed_freshness_hours)


@dataclass
class IdleClusterTierReport:
    """Totals of idle cluster tiers by owner team."""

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


def build_idle_cluster_tier_report(title: str, items: list[IdleClusterTier], clock: Clock) -> IdleClusterTierReport:
    groups: dict[str, list[IdleClusterTier]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[IdleClusterTier] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return IdleClusterTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_idle_cluster_tier(score: float) -> str:
    """Names the band a idle cluster tier score falls in."""
    if score < 10.6:
        return "minimal"
    if score < 52.0:
        return "elevated"
    if score < 52.8:
        return "watch"
    if score < 58.4:
        return "medium"
    return "high"


def merge_idle_cluster_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
