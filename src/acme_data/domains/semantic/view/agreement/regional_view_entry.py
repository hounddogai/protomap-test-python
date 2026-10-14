"""Regional view entries: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalViewEntryStatus(StrEnum):
    """Where a regional view entry is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RegionalViewEntry:
    """The record of a regional view entry and its current status."""

    code: str
    label: str
    attributes: dict[str, str]
    ends_at: int
    watermark: int
    cost: float
    status: RegionalViewEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalViewEntryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalViewEntryStatus) -> bool:
        match self.status:
            case RegionalViewEntryStatus.CREATED:
                return next_ == RegionalViewEntryStatus.VALIDATED or next_ == RegionalViewEntryStatus.PUBLISHED
            case RegionalViewEntryStatus.VALIDATED:
                match next_:
                    case RegionalViewEntryStatus.PUBLISHED | RegionalViewEntryStatus.RETIRED:
                        return True
                return False
            case RegionalViewEntryStatus.PUBLISHED:
                return next_ == RegionalViewEntryStatus.RETIRED
        return False

    def move_to(self, next_: RegionalViewEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional view entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_total(self) -> float:
        return round(float(self.watermark) - self.cost, 2)

    def copy(self) -> RegionalViewEntry:
        return RegionalViewEntry(
            code=self.code,
            label=self.label,
            attributes=self.attributes,
            ends_at=self.ends_at,
            watermark=self.watermark,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_view_entry(code: str, label: str) -> RegionalViewEntry:
    """Starts a regional view entry in status created."""
    return RegionalViewEntry(
        code=code,
        label=label,
        attributes={},
        ends_at=0,
        watermark=0,
        cost=0.0,
        status=RegionalViewEntryStatus.CREATED,
    )


class RegionalViewEntryRule(Protocol):
    """A rule a regional view entry must pass. Check returns its problems, or none."""

    def check(self, item: RegionalViewEntry) -> list[str]: ...


@dataclass
class RegionalViewEntryCostRangeRule:
    min: float
    max: float

    def check(self, item: RegionalViewEntry) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalViewEntryAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RegionalViewEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class RegionalViewEntryWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: RegionalViewEntry) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class RegionalViewEntryValidator:
    """Runs every rule of a regional view entry."""

    rules: list[RegionalViewEntryRule]

    def validate(self, item: RegionalViewEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalViewEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalViewEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_view_entry_validator() -> RegionalViewEntryValidator:
    return RegionalViewEntryValidator(
        rules=[RegionalViewEntryCostRangeRule(min=0.3, max=4912.9), RegionalViewEntryAllowedCodeRule(allowed=["manual", "manual"]), RegionalViewEntryWatermarkRangeRule(min=16, max=120)],
    )


@dataclass
class RegionalViewEntryView:
    """How screens and exports show a regional view entry."""

    code: str
    label: str
    ends_at_text: str
    watermark: str
    cost: str
    status_label: str


def to_regional_view_entry_view(item: RegionalViewEntry) -> RegionalViewEntryView:
    return RegionalViewEntryView(
        code=truncate(item.code, 40),
        label=item.label,
        ends_at_text=str(item.ends_at),
        watermark=str(item.watermark),
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_view_entry_views(items: list[RegionalViewEntry]) -> list[RegionalViewEntryView]:
    views: list[RegionalViewEntryView] = []
    for item in items:
        views.append(to_regional_view_entry_view(item))
    return views


def sum_regional_view_entry_view(view: RegionalViewEntryView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    parsed_watermark = int(view.watermark)
    parsed_cost = float(view.cost)
    return float(parsed_ends_at) + float(parsed_watermark) + parsed_cost


@dataclass
class RegionalViewEntryReport:
    """Totals of regional view entries by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_regional_view_entry_report(
    title: str,
    items: list[RegionalViewEntry],
    clock: Clock,
) -> RegionalViewEntryReport:
    groups: dict[str, list[RegionalViewEntry]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalViewEntry] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return RegionalViewEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_regional_view_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_regional_view_entry_code(code: str) -> str:
    """Puts a regional view entry code in its canonical RVE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RVE-"):
        return clean
    return f"RVE-{clean.replace(' ', '-')}"


def regional_view_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 85795.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 85795.0:
            break
        spent += amount
        accepted += 1
    return accepted


def regional_view_entry_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
