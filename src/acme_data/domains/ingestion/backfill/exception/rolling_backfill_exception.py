"""Rolling backfill exceptions: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingBackfillExceptionStatus(StrEnum):
    """Where a rolling backfill exception is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RollingBackfillException:
    """A rolling backfill exception. Its code is unique within a tenant."""

    code: str
    name: str
    drift: float
    watermark: int
    limit: int
    budget: float
    null_ratio: float
    margin: float
    duration_minutes: int
    source: str
    category: str
    status: RollingBackfillExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingBackfillExceptionStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RollingBackfillExceptionStatus) -> bool:
        match self.status:
            case RollingBackfillExceptionStatus.OPEN:
                match next_:
                    case RollingBackfillExceptionStatus.REOPENED | RollingBackfillExceptionStatus.ARCHIVED:
                        return True
                return False
            case RollingBackfillExceptionStatus.IN_REVIEW:
                match next_:
                    case RollingBackfillExceptionStatus.RESOLVED:
                        return True
                return False
            case RollingBackfillExceptionStatus.RESOLVED:
                return next_ == RollingBackfillExceptionStatus.ARCHIVED
            case RollingBackfillExceptionStatus.REOPENED:
                match next_:
                    case RollingBackfillExceptionStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingBackfillExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling backfill exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_volume(self) -> float:
        return round(float(self.limit) + float(self.duration_minutes), 2)

    def copy(self) -> RollingBackfillException:
        return RollingBackfillException(
            code=self.code,
            name=self.name,
            drift=self.drift,
            watermark=self.watermark,
            limit=self.limit,
            budget=self.budget,
            null_ratio=self.null_ratio,
            margin=self.margin,
            duration_minutes=self.duration_minutes,
            source=self.source,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_rolling_backfill_exception(code: str, name: str) -> RollingBackfillException:
    """Starts a rolling backfill exception in status open."""
    return RollingBackfillException(
        code=code,
        name=name,
        drift=0.0,
        watermark=0,
        limit=0,
        budget=0.0,
        null_ratio=0.0,
        margin=0.0,
        duration_minutes=0,
        source="",
        category="",
        status=RollingBackfillExceptionStatus.OPEN,
    )


class RollingBackfillExceptionRule(Protocol):
    """A rule a rolling backfill exception must pass. Check returns its problems, or none."""

    def check(self, item: RollingBackfillException) -> list[str]: ...


@dataclass
class RollingBackfillExceptionRequiredSourceRule:
    message: str

    def check(self, item: RollingBackfillException) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingBackfillExceptionLimitRangeRule:
    min: int
    max: int

    def check(self, item: RollingBackfillException) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class RollingBackfillExceptionRequiredCodeRule:
    message: str

    def check(self, item: RollingBackfillException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingBackfillExceptionValidator:
    """Runs every rule of a rolling backfill exception."""

    rules: list[RollingBackfillExceptionRule]

    def validate(self, item: RollingBackfillException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingBackfillException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingBackfillException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_backfill_exception_validator() -> RollingBackfillExceptionValidator:
    return RollingBackfillExceptionValidator(
        rules=[RollingBackfillExceptionRequiredSourceRule(message="rolling backfill exception needs this field"), RollingBackfillExceptionLimitRangeRule(min=64, max=255), RollingBackfillExceptionRequiredCodeRule(message="rolling backfill exception needs a value")],
    )


@dataclass
class RollingBackfillExceptionView:
    """How screens and exports show a rolling backfill exception."""

    code: str
    name: str
    drift_text: str
    watermark: str
    limit: str
    budget: str
    null_ratio_text: str
    margin: str
    duration_minutes_text: str
    source: str
    category: str
    status_label: str


def to_rolling_backfill_exception_view(item: RollingBackfillException) -> RollingBackfillExceptionView:
    return RollingBackfillExceptionView(
        code=item.code,
        name=item.name,
        drift_text=format(item.drift, ".2f"),
        watermark=str(item.watermark),
        limit=str(item.limit),
        budget=format(item.budget, ".2f"),
        null_ratio_text=format(item.null_ratio, ".2f"),
        margin=format(item.margin, ".2f"),
        duration_minutes_text=str(item.duration_minutes),
        source=truncate(item.source, 80),
        category=item.category,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_backfill_exception_views(
    items: list[RollingBackfillException],
) -> list[RollingBackfillExceptionView]:
    views: list[RollingBackfillExceptionView] = []
    for item in items:
        views.append(to_rolling_backfill_exception_view(item))
    return views


def sum_rolling_backfill_exception_view(view: RollingBackfillExceptionView) -> float:
    parsed_drift = float(view.drift_text)
    parsed_watermark = int(view.watermark)
    parsed_limit = int(view.limit)
    return parsed_drift + float(parsed_watermark) + float(parsed_limit)


@dataclass
class RollingBackfillExceptionReport:
    """Totals of rolling backfill exceptions by source."""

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


def build_rolling_backfill_exception_report(
    title: str,
    items: list[RollingBackfillException],
    clock: Clock,
) -> RollingBackfillExceptionReport:
    groups: dict[str, list[RollingBackfillException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingBackfillException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return RollingBackfillExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_rolling_backfill_exception(score: float) -> str:
    """Names the band a rolling backfill exception score falls in."""
    if score < 7.3:
        return "watch"
    if score < 28.5:
        return "elevated"
    if score < 49.1:
        return "low"
    return "high"


def rolling_backfill_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.0
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_rolling_backfill_exception_code(code: str) -> str:
    """Puts a rolling backfill exception code in its canonical RBE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RBE-"):
        return clean
    return f"RBE-{clean.replace(' ', '-')}"
