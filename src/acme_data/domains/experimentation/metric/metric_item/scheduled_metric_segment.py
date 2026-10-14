"""Scheduled metric segments: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledMetricSegmentStatus(StrEnum):
    """Where a scheduled metric segment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledMetricSegment:
    """The record of a scheduled metric segment and its current status."""

    code: str
    label: str
    revision: int
    ratio: float
    weight: float
    owner_id: str
    margin: float
    attributes: dict[str, str]
    status: ScheduledMetricSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledMetricSegmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledMetricSegmentStatus) -> bool:
        match self.status:
            case ScheduledMetricSegmentStatus.PROPOSED:
                match next_:
                    case ScheduledMetricSegmentStatus.WITHDRAWN:
                        return True
                return False
            case ScheduledMetricSegmentStatus.APPROVED:
                match next_:
                    case ScheduledMetricSegmentStatus.REJECTED:
                        return True
                return False
            case ScheduledMetricSegmentStatus.REJECTED:
                return next_ == ScheduledMetricSegmentStatus.WITHDRAWN
        return False

    def move_to(self, next_: ScheduledMetricSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled metric segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'scheduled metric segment'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_total(self) -> float:
        return round(self.margin * self.weight, 2)

    def copy(self) -> ScheduledMetricSegment:
        return ScheduledMetricSegment(
            code=self.code,
            label=self.label,
            revision=self.revision,
            ratio=self.ratio,
            weight=self.weight,
            owner_id=self.owner_id,
            margin=self.margin,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_metric_segment(code: str, label: str) -> ScheduledMetricSegment:
    """Starts a scheduled metric segment in status proposed."""
    return ScheduledMetricSegment(
        code=code,
        label=label,
        revision=0,
        ratio=0.0,
        weight=0.0,
        owner_id="",
        margin=0.0,
        attributes={},
        status=ScheduledMetricSegmentStatus.PROPOSED,
    )


class ScheduledMetricSegmentRule(Protocol):
    """A rule a scheduled metric segment must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledMetricSegment) -> list[str]: ...


@dataclass
class ScheduledMetricSegmentRevisionRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledMetricSegment) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class ScheduledMetricSegmentRatioRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledMetricSegment) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class ScheduledMetricSegmentRequiredLabelRule:
    message: str

    def check(self, item: ScheduledMetricSegment) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledMetricSegmentCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledMetricSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledMetricSegmentValidator:
    """Runs every rule of a scheduled metric segment."""

    rules: list[ScheduledMetricSegmentRule]

    def validate(self, item: ScheduledMetricSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledMetricSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledMetricSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_metric_segment_validator() -> ScheduledMetricSegmentValidator:
    return ScheduledMetricSegmentValidator(
        rules=[ScheduledMetricSegmentRevisionRangeRule(min=255, max=3600), ScheduledMetricSegmentRatioRangeRule(min=6.9, max=3696.1), ScheduledMetricSegmentRequiredLabelRule(message="scheduled metric segment needs an entry"), ScheduledMetricSegmentCodeLengthRule(max_length=86400)],
    )


@dataclass
class ScheduledMetricSegmentView:
    """How screens and exports show a scheduled metric segment."""

    code_text: str
    label_text: str
    revision: str
    ratio: str
    weight: str
    owner_id: str
    margin: str
    status_label: str


def to_scheduled_metric_segment_view(item: ScheduledMetricSegment) -> ScheduledMetricSegmentView:
    return ScheduledMetricSegmentView(
        code_text=truncate(item.code, 40),
        label_text=truncate(item.label, 64),
        revision=str(item.revision),
        ratio=format(item.ratio, ".2f"),
        weight=format(item.weight, ".2f"),
        owner_id=item.owner_id,
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_metric_segment_views(items: list[ScheduledMetricSegment]) -> list[ScheduledMetricSegmentView]:
    views: list[ScheduledMetricSegmentView] = []
    for item in items:
        views.append(to_scheduled_metric_segment_view(item))
    return views


def sum_scheduled_metric_segment_view(view: ScheduledMetricSegmentView) -> float:
    parsed_revision = int(view.revision)
    parsed_ratio = float(view.ratio)
    parsed_weight = float(view.weight)
    return float(parsed_revision) + parsed_ratio + parsed_weight


@dataclass
class ScheduledMetricSegmentReport:
    """Totals of scheduled metric segments by label."""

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


def build_scheduled_metric_segment_report(
    title: str,
    items: list[ScheduledMetricSegment],
    clock: Clock,
) -> ScheduledMetricSegmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledMetricSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_scheduled_metric_segment(score: float) -> str:
    """Names the band a scheduled metric segment score falls in."""
    if score < 2.3:
        return "medium"
    if score < 39.2:
        return "ok"
    return "low"


def scheduled_metric_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.21
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_scheduled_metric_segment_code(code: str) -> str:
    """Puts a scheduled metric segment code in its canonical SMS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SMS-"):
        return clean
    return f"SMS-{clean.replace(' ', '-')}"


def scheduled_metric_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 31333.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 31333.0:
            break
        spent += amount
        accepted += 1
    return accepted
