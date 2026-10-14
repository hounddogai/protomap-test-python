"""Seasonal connector overrides: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalConnectorOverrideStatus(StrEnum):
    """Where a seasonal connector override is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SeasonalConnectorOverride:
    """A seasonal connector override. Its code is unique within a tenant."""

    code: str
    name: str
    sample_rate: float
    revision: int
    category: str
    approved: bool
    segment: str
    status: SeasonalConnectorOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalConnectorOverrideStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SeasonalConnectorOverrideStatus) -> bool:
        match self.status:
            case SeasonalConnectorOverrideStatus.OPEN:
                return next_ == SeasonalConnectorOverrideStatus.RESOLVED or next_ == SeasonalConnectorOverrideStatus.REOPENED
            case SeasonalConnectorOverrideStatus.IN_REVIEW:
                return next_ == SeasonalConnectorOverrideStatus.REOPENED
            case SeasonalConnectorOverrideStatus.RESOLVED:
                return next_ == SeasonalConnectorOverrideStatus.REOPENED or next_ == SeasonalConnectorOverrideStatus.ARCHIVED
            case SeasonalConnectorOverrideStatus.REOPENED:
                match next_:
                    case SeasonalConnectorOverrideStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalConnectorOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal connector override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'seasonal connector override'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.revision) - self.sample_rate, 2)

    def copy(self) -> SeasonalConnectorOverride:
        return SeasonalConnectorOverride(
            code=self.code,
            name=self.name,
            sample_rate=self.sample_rate,
            revision=self.revision,
            category=self.category,
            approved=self.approved,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_seasonal_connector_override(code: str, name: str) -> SeasonalConnectorOverride:
    """Starts a seasonal connector override in status open."""
    return SeasonalConnectorOverride(
        code=code,
        name=name,
        sample_rate=0.0,
        revision=0,
        category="",
        approved=False,
        segment="",
        status=SeasonalConnectorOverrideStatus.OPEN,
    )


class SeasonalConnectorOverrideRule(Protocol):
    """A rule a seasonal connector override must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalConnectorOverride) -> list[str]: ...


@dataclass
class SeasonalConnectorOverrideRevisionRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalConnectorOverride) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalConnectorOverrideAllowedSegmentRule:
    allowed: list[str]

    def check(self, item: SeasonalConnectorOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.segment) in self.allowed:
            return [f"segment {item.segment} is not allowed"]
        return []


@dataclass
class SeasonalConnectorOverrideSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalConnectorOverride) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class SeasonalConnectorOverrideRequiredCategoryRule:
    message: str

    def check(self, item: SeasonalConnectorOverride) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalConnectorOverrideRequiredCodeRule:
    message: str

    def check(self, item: SeasonalConnectorOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalConnectorOverrideRequiredNameRule:
    message: str

    def check(self, item: SeasonalConnectorOverride) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalConnectorOverrideValidator:
    """Runs every rule of a seasonal connector override."""

    rules: list[SeasonalConnectorOverrideRule]

    def validate(self, item: SeasonalConnectorOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalConnectorOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalConnectorOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_connector_override_validator() -> SeasonalConnectorOverrideValidator:
    return SeasonalConnectorOverrideValidator(
        rules=[SeasonalConnectorOverrideRevisionRangeRule(min=16, max=32), SeasonalConnectorOverrideAllowedSegmentRule(allowed=["strict"]), SeasonalConnectorOverrideSampleRateRangeRule(min=0.3, max=240.1), SeasonalConnectorOverrideRequiredCategoryRule(message="seasonal connector override needs this field"), SeasonalConnectorOverrideRequiredCodeRule(message="seasonal connector override needs this field"), SeasonalConnectorOverrideRequiredNameRule(message="seasonal connector override needs an entry")],
    )


@dataclass
class SeasonalConnectorOverrideView:
    """How screens and exports show a seasonal connector override."""

    code_text: str
    name: str
    sample_rate: str
    revision: str
    category: str
    approved: str
    segment_text: str
    status_label: str


def to_seasonal_connector_override_view(item: SeasonalConnectorOverride) -> SeasonalConnectorOverrideView:
    return SeasonalConnectorOverrideView(
        code_text=item.code,
        name=item.name,
        sample_rate=format(item.sample_rate, ".2f"),
        revision=str(item.revision),
        category=item.category,
        approved=f"{item.approved}",
        segment_text=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_connector_override_views(
    items: list[SeasonalConnectorOverride],
) -> list[SeasonalConnectorOverrideView]:
    views: list[SeasonalConnectorOverrideView] = []
    for item in items:
        views.append(to_seasonal_connector_override_view(item))
    return views


def sum_seasonal_connector_override_view(view: SeasonalConnectorOverrideView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_revision = int(view.revision)
    return parsed_sample_rate + float(parsed_revision)


@dataclass
class SeasonalConnectorOverrideReport:
    """Totals of seasonal connector overrides by category."""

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


def build_seasonal_connector_override_report(
    title: str,
    items: list[SeasonalConnectorOverride],
    clock: Clock,
) -> SeasonalConnectorOverrideReport:
    groups: dict[str, list[SeasonalConnectorOverride]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalConnectorOverride] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return SeasonalConnectorOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_connector_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 33275.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 33275.0:
            break
        spent += amount
        accepted += 1
    return accepted


def seasonal_connector_override_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_seasonal_connector_override(score: float) -> str:
    """Names the band a seasonal connector override score falls in."""
    if score < 18.3:
        return "medium"
    if score < 54.5:
        return "ok"
    if score < 90.7:
        return "minimal"
    return "low"


def seasonal_connector_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.14
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
