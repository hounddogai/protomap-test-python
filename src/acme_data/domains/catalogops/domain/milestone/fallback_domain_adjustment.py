"""Fallback domain adjustments: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackDomainAdjustmentStatus(StrEnum):
    """Where a fallback domain adjustment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackDomainAdjustment:
    """A fallback domain adjustment as the domain team keeps it."""

    code: str
    label: str
    limit: int
    null_ratio: float
    freshness_hours: int
    column: str
    timezone: str
    status: FallbackDomainAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackDomainAdjustmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackDomainAdjustmentStatus) -> bool:
        match self.status:
            case FallbackDomainAdjustmentStatus.CREATED:
                return next_ == FallbackDomainAdjustmentStatus.PUBLISHED
            case FallbackDomainAdjustmentStatus.VALIDATED:
                match next_:
                    case FallbackDomainAdjustmentStatus.PUBLISHED | FallbackDomainAdjustmentStatus.RETIRED:
                        return True
                return False
            case FallbackDomainAdjustmentStatus.PUBLISHED:
                match next_:
                    case FallbackDomainAdjustmentStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackDomainAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback domain adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_volume(self) -> float:
        return round(float(self.freshness_hours) - self.null_ratio, 2)

    def copy(self) -> FallbackDomainAdjustment:
        return FallbackDomainAdjustment(
            code=self.code,
            label=self.label,
            limit=self.limit,
            null_ratio=self.null_ratio,
            freshness_hours=self.freshness_hours,
            column=self.column,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_fallback_domain_adjustment(code: str, label: str) -> FallbackDomainAdjustment:
    """Starts a fallback domain adjustment in status created."""
    return FallbackDomainAdjustment(
        code=code,
        label=label,
        limit=0,
        null_ratio=0.0,
        freshness_hours=0,
        column="",
        timezone="",
        status=FallbackDomainAdjustmentStatus.CREATED,
    )


class FallbackDomainAdjustmentRule(Protocol):
    """A rule a fallback domain adjustment must pass. Check returns its problems, or none."""

    def check(self, item: FallbackDomainAdjustment) -> list[str]: ...


@dataclass
class FallbackDomainAdjustmentTimezoneLengthRule:
    max_length: int

    def check(self, item: FallbackDomainAdjustment) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackDomainAdjustmentRequiredTimezoneRule:
    message: str

    def check(self, item: FallbackDomainAdjustment) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackDomainAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: FallbackDomainAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackDomainAdjustmentLimitRangeRule:
    min: int
    max: int

    def check(self, item: FallbackDomainAdjustment) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackDomainAdjustmentColumnLengthRule:
    max_length: int

    def check(self, item: FallbackDomainAdjustment) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackDomainAdjustmentFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: FallbackDomainAdjustment) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackDomainAdjustmentValidator:
    """Runs every rule of a fallback domain adjustment."""

    rules: list[FallbackDomainAdjustmentRule]

    def validate(self, item: FallbackDomainAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackDomainAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackDomainAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_domain_adjustment_validator() -> FallbackDomainAdjustmentValidator:
    return FallbackDomainAdjustmentValidator(
        rules=[FallbackDomainAdjustmentTimezoneLengthRule(max_length=64), FallbackDomainAdjustmentRequiredTimezoneRule(message="fallback domain adjustment needs an entry"), FallbackDomainAdjustmentCodePrefixRule(prefix="ACM"), FallbackDomainAdjustmentLimitRangeRule(min=120, max=1000), FallbackDomainAdjustmentColumnLengthRule(max_length=255), FallbackDomainAdjustmentFreshnessHoursRangeRule(min=120, max=86400)],
    )


@dataclass
class FallbackDomainAdjustmentView:
    """How screens and exports show a fallback domain adjustment."""

    code_text: str
    label: str
    limit: str
    null_ratio: str
    freshness_hours: str
    column: str
    timezone_text: str
    status_label: str


def to_fallback_domain_adjustment_view(item: FallbackDomainAdjustment) -> FallbackDomainAdjustmentView:
    return FallbackDomainAdjustmentView(
        code_text=item.code,
        label=item.label,
        limit=str(item.limit),
        null_ratio=format(item.null_ratio, ".2f"),
        freshness_hours=str(item.freshness_hours),
        column=item.column,
        timezone_text=truncate(item.timezone, 40),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_domain_adjustment_views(
    items: list[FallbackDomainAdjustment],
) -> list[FallbackDomainAdjustmentView]:
    views: list[FallbackDomainAdjustmentView] = []
    for item in items:
        views.append(to_fallback_domain_adjustment_view(item))
    return views


def sum_fallback_domain_adjustment_view(view: FallbackDomainAdjustmentView) -> float:
    parsed_limit = int(view.limit)
    parsed_null_ratio = float(view.null_ratio)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_limit) + parsed_null_ratio + float(parsed_freshness_hours)


@dataclass
class FallbackDomainAdjustmentReport:
    """Totals of fallback domain adjustments by label."""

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


def build_fallback_domain_adjustment_report(
    title: str,
    items: list[FallbackDomainAdjustment],
    clock: Clock,
) -> FallbackDomainAdjustmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return FallbackDomainAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def fallback_domain_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def fallback_domain_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.1
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_fallback_domain_adjustment_code(code: str) -> str:
    """Puts a fallback domain adjustment code in its canonical FDA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FDA-"):
        return clean
    return f"FDA-{clean.replace(' ', '-')}"


def classify_fallback_domain_adjustment(score: float) -> str:
    """Names the band a fallback domain adjustment score falls in."""
    if score < 35.5:
        return "elevated"
    if score < 48.3:
        return "minimal"
    if score < 61.9:
        return "high"
    if score < 81.9:
        return "critical"
    return "ok"
