"""Deployment adjustments: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DeploymentAdjustmentStatus(StrEnum):
    """Where a deployment adjustment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DeploymentAdjustment:
    """One deployment adjustment, with what the planners need to act on it."""

    code: str
    name: str
    archived: bool
    partition: str
    segment: str
    priority: int
    reviewer: str
    dataset_id: str
    ratio: float
    rate: float
    status: DeploymentAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentAdjustmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DeploymentAdjustmentStatus) -> bool:
        match self.status:
            case DeploymentAdjustmentStatus.NEW:
                match next_:
                    case DeploymentAdjustmentStatus.QUEUED:
                        return True
                return False
            case DeploymentAdjustmentStatus.QUEUED:
                match next_:
                    case DeploymentAdjustmentStatus.DONE:
                        return True
                return False
            case DeploymentAdjustmentStatus.RUNNING:
                return next_ == DeploymentAdjustmentStatus.DONE or next_ == DeploymentAdjustmentStatus.FAILED
            case DeploymentAdjustmentStatus.DONE:
                match next_:
                    case DeploymentAdjustmentStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: DeploymentAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'deployment adjustment'} {self.code}"

    def adjusted_value(self) -> float:
        return round(self.ratio - self.rate, 2)

    def copy(self) -> DeploymentAdjustment:
        return DeploymentAdjustment(
            code=self.code,
            name=self.name,
            archived=self.archived,
            partition=self.partition,
            segment=self.segment,
            priority=self.priority,
            reviewer=self.reviewer,
            dataset_id=self.dataset_id,
            ratio=self.ratio,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_deployment_adjustment(code: str, name: str) -> DeploymentAdjustment:
    """Starts a deployment adjustment in status new."""
    return DeploymentAdjustment(
        code=code,
        name=name,
        archived=False,
        partition="",
        segment="",
        priority=0,
        reviewer="",
        dataset_id="",
        ratio=0.0,
        rate=0.0,
        status=DeploymentAdjustmentStatus.NEW,
    )


class DeploymentAdjustmentRule(Protocol):
    """A rule a deployment adjustment must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentAdjustment) -> list[str]: ...


@dataclass
class DeploymentAdjustmentRequiredSegmentRule:
    message: str

    def check(self, item: DeploymentAdjustment) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentAdjustmentRatioRangeRule:
    min: float
    max: float

    def check(self, item: DeploymentAdjustment) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DeploymentAdjustmentPartitionLengthRule:
    max_length: int

    def check(self, item: DeploymentAdjustment) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentAdjustmentNameLengthRule:
    max_length: int

    def check(self, item: DeploymentAdjustment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentAdjustmentValidator:
    """Runs every rule of a deployment adjustment."""

    rules: list[DeploymentAdjustmentRule]

    def validate(self, item: DeploymentAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeploymentAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_adjustment_validator() -> DeploymentAdjustmentValidator:
    return DeploymentAdjustmentValidator(
        rules=[DeploymentAdjustmentRequiredSegmentRule(message="deployment adjustment needs an entry"), DeploymentAdjustmentRatioRangeRule(min=7.0, max=2274.5), DeploymentAdjustmentPartitionLengthRule(max_length=32), DeploymentAdjustmentNameLengthRule(max_length=64)],
    )


@dataclass
class DeploymentAdjustmentView:
    """How screens and exports show a deployment adjustment."""

    code: str
    name: str
    archived_text: str
    partition_text: str
    segment: str
    priority: str
    reviewer_text: str
    dataset_id: str
    ratio_text: str
    rate: str
    status_label: str


def to_deployment_adjustment_view(item: DeploymentAdjustment) -> DeploymentAdjustmentView:
    return DeploymentAdjustmentView(
        code=truncate(item.code, 64),
        name=item.name,
        archived_text=f"{item.archived}",
        partition_text=item.partition,
        segment=item.segment,
        priority=str(item.priority),
        reviewer_text=item.reviewer,
        dataset_id=item.dataset_id,
        ratio_text=format(item.ratio, ".2f"),
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_deployment_adjustment_views(items: list[DeploymentAdjustment]) -> list[DeploymentAdjustmentView]:
    views: list[DeploymentAdjustmentView] = []
    for item in items:
        views.append(to_deployment_adjustment_view(item))
    return views


def sum_deployment_adjustment_view(view: DeploymentAdjustmentView) -> float:
    parsed_priority = int(view.priority)
    parsed_ratio = float(view.ratio_text)
    parsed_rate = float(view.rate)
    return float(parsed_priority) + parsed_ratio + parsed_rate


@dataclass
class DeploymentAdjustmentReport:
    """Totals of deployment adjustments by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_deployment_adjustment_report(
    title: str,
    items: list[DeploymentAdjustment],
    clock: Clock,
) -> DeploymentAdjustmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return DeploymentAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def deployment_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.32
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_deployment_adjustment_code(code: str) -> str:
    """Puts a deployment adjustment code in its canonical DA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DA-"):
        return clean
    return f"DA-{clean.replace(' ', '-')}"


def classify_deployment_adjustment(score: float) -> str:
    """Names the band a deployment adjustment score falls in."""
    if score < 40.8:
        return "watch"
    if score < 62.6:
        return "minimal"
    if score < 92.2:
        return "high"
    if score < 93.5:
        return "ok"
    return "critical"


def deployment_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
