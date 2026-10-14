"""Fallback shadow summaries: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackShadowSummaryStatus(StrEnum):
    """Where a fallback shadow summary is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FallbackShadowSummary:
    """A fallback shadow summary. Its code is unique within a tenant."""

    code: str
    title: str
    version: int
    label: str
    ceiling: float
    weight: float
    window_days: int
    phone: str
    status: FallbackShadowSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackShadowSummaryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FallbackShadowSummaryStatus) -> bool:
        match self.status:
            case FallbackShadowSummaryStatus.OPEN:
                match next_:
                    case FallbackShadowSummaryStatus.RESOLVED | FallbackShadowSummaryStatus.REOPENED:
                        return True
                return False
            case FallbackShadowSummaryStatus.IN_REVIEW:
                match next_:
                    case FallbackShadowSummaryStatus.REOPENED | FallbackShadowSummaryStatus.ARCHIVED:
                        return True
                return False
            case FallbackShadowSummaryStatus.RESOLVED:
                return next_ == FallbackShadowSummaryStatus.REOPENED or next_ == FallbackShadowSummaryStatus.ARCHIVED
            case FallbackShadowSummaryStatus.REOPENED:
                return next_ == FallbackShadowSummaryStatus.ARCHIVED
        return False

    def move_to(self, next_: FallbackShadowSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback shadow summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{'fallback shadow summary'} {self.code}"

    def net_volume(self) -> float:
        return round(self.weight - float(self.window_days), 2)

    def copy(self) -> FallbackShadowSummary:
        return FallbackShadowSummary(
            code=self.code,
            title=self.title,
            version=self.version,
            label=self.label,
            ceiling=self.ceiling,
            weight=self.weight,
            window_days=self.window_days,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_shadow_summary(code: str, title: str) -> FallbackShadowSummary:
    """Starts a fallback shadow summary in status open."""
    return FallbackShadowSummary(
        code=code,
        title=title,
        version=0,
        label="",
        ceiling=0.0,
        weight=0.0,
        window_days=0,
        phone="",
        status=FallbackShadowSummaryStatus.OPEN,
    )


class FallbackShadowSummaryRule(Protocol):
    """A rule a fallback shadow summary must pass. Check returns its problems, or none."""

    def check(self, item: FallbackShadowSummary) -> list[str]: ...


@dataclass
class FallbackShadowSummaryRequiredLabelRule:
    message: str

    def check(self, item: FallbackShadowSummary) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackShadowSummaryRequiredPhoneRule:
    message: str

    def check(self, item: FallbackShadowSummary) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackShadowSummaryWeightRangeRule:
    min: float
    max: float

    def check(self, item: FallbackShadowSummary) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackShadowSummaryCodePrefixRule:
    prefix: str

    def check(self, item: FallbackShadowSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackShadowSummaryPhoneLengthRule:
    max_length: int

    def check(self, item: FallbackShadowSummary) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackShadowSummaryValidator:
    """Runs every rule of a fallback shadow summary."""

    rules: list[FallbackShadowSummaryRule]

    def validate(self, item: FallbackShadowSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackShadowSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackShadowSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_shadow_summary_validator() -> FallbackShadowSummaryValidator:
    return FallbackShadowSummaryValidator(
        rules=[FallbackShadowSummaryRequiredLabelRule(message="fallback shadow summary needs a value"), FallbackShadowSummaryRequiredPhoneRule(message="fallback shadow summary needs this field"), FallbackShadowSummaryWeightRangeRule(min=8.2, max=2371.1), FallbackShadowSummaryCodePrefixRule(prefix="X"), FallbackShadowSummaryPhoneLengthRule(max_length=255)],
    )


@dataclass
class FallbackShadowSummaryView:
    """How screens and exports show a fallback shadow summary."""

    code_text: str
    title: str
    version_text: str
    label_text: str
    ceiling: str
    weight: str
    window_days: str
    phone: str
    status_label: str


def to_fallback_shadow_summary_view(item: FallbackShadowSummary) -> FallbackShadowSummaryView:
    return FallbackShadowSummaryView(
        code_text=item.code,
        title=item.title,
        version_text=str(item.version),
        label_text=truncate(item.label, 40),
        ceiling=format(item.ceiling, ".2f"),
        weight=format(item.weight, ".2f"),
        window_days=str(item.window_days),
        phone=item.phone,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_shadow_summary_views(items: list[FallbackShadowSummary]) -> list[FallbackShadowSummaryView]:
    views: list[FallbackShadowSummaryView] = []
    for item in items:
        views.append(to_fallback_shadow_summary_view(item))
    return views


def sum_fallback_shadow_summary_view(view: FallbackShadowSummaryView) -> float:
    parsed_version = int(view.version_text)
    parsed_ceiling = float(view.ceiling)
    parsed_weight = float(view.weight)
    return float(parsed_version) + parsed_ceiling + parsed_weight


@dataclass
class FallbackShadowSummaryReport:
    """Totals of fallback shadow summaries by title."""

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


def build_fallback_shadow_summary_report(
    title: str,
    items: list[FallbackShadowSummary],
    clock: Clock,
) -> FallbackShadowSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return FallbackShadowSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_fallback_shadow_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_shadow_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 26780.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 26780.0:
            break
        spent += amount
        accepted += 1
    return accepted
