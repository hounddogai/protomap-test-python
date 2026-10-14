"""Primary dimension audits: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryDimensionAuditStatus(StrEnum):
    """Where a primary dimension audit is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PrimaryDimensionAudit:
    """The record of a primary dimension audit and its current status."""

    code: str
    label: str
    sample_rate: float
    external_ref: str
    grace_days: int
    minimum: float
    archived: bool
    sequence: int
    budget: float
    summary: str
    status: PrimaryDimensionAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryDimensionAuditStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PrimaryDimensionAuditStatus) -> bool:
        match self.status:
            case PrimaryDimensionAuditStatus.PLANNED:
                match next_:
                    case PrimaryDimensionAuditStatus.COMPLETED:
                        return True
                return False
            case PrimaryDimensionAuditStatus.SCHEDULED:
                match next_:
                    case PrimaryDimensionAuditStatus.IN_PROGRESS | PrimaryDimensionAuditStatus.COMPLETED:
                        return True
                return False
            case PrimaryDimensionAuditStatus.IN_PROGRESS:
                return next_ == PrimaryDimensionAuditStatus.COMPLETED
            case PrimaryDimensionAuditStatus.COMPLETED:
                return next_ == PrimaryDimensionAuditStatus.CANCELLED
        return False

    def move_to(self, next_: PrimaryDimensionAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary dimension audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_value(self) -> float:
        return round(self.budget + self.sample_rate, 2)

    def copy(self) -> PrimaryDimensionAudit:
        return PrimaryDimensionAudit(
            code=self.code,
            label=self.label,
            sample_rate=self.sample_rate,
            external_ref=self.external_ref,
            grace_days=self.grace_days,
            minimum=self.minimum,
            archived=self.archived,
            sequence=self.sequence,
            budget=self.budget,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_dimension_audit(code: str, label: str) -> PrimaryDimensionAudit:
    """Starts a primary dimension audit in status planned."""
    return PrimaryDimensionAudit(
        code=code,
        label=label,
        sample_rate=0.0,
        external_ref="",
        grace_days=0,
        minimum=0.0,
        archived=False,
        sequence=0,
        budget=0.0,
        summary="",
        status=PrimaryDimensionAuditStatus.PLANNED,
    )


class PrimaryDimensionAuditRule(Protocol):
    """A rule a primary dimension audit must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryDimensionAudit) -> list[str]: ...


@dataclass
class PrimaryDimensionAuditRequiredSummaryRule:
    message: str

    def check(self, item: PrimaryDimensionAudit) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryDimensionAuditSummaryLengthRule:
    max_length: int

    def check(self, item: PrimaryDimensionAudit) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryDimensionAuditSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryDimensionAudit) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class PrimaryDimensionAuditValidator:
    """Runs every rule of a primary dimension audit."""

    rules: list[PrimaryDimensionAuditRule]

    def validate(self, item: PrimaryDimensionAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryDimensionAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryDimensionAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_dimension_audit_validator() -> PrimaryDimensionAuditValidator:
    return PrimaryDimensionAuditValidator(
        rules=[PrimaryDimensionAuditRequiredSummaryRule(message="primary dimension audit needs this field"), PrimaryDimensionAuditSummaryLengthRule(max_length=120), PrimaryDimensionAuditSampleRateRangeRule(min=4.2, max=1493.1)],
    )


@dataclass
class PrimaryDimensionAuditReport:
    """Totals of primary dimension audits by label."""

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


def build_primary_dimension_audit_report(
    title: str,
    items: list[PrimaryDimensionAudit],
    clock: Clock,
) -> PrimaryDimensionAuditReport:
    groups: dict[str, list[PrimaryDimensionAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryDimensionAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return PrimaryDimensionAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_primary_dimension_audit(score: float) -> str:
    """Names the band a primary dimension audit score falls in."""
    if score < 50.7:
        return "medium"
    if score < 65.8:
        return "minimal"
    if score < 82.5:
        return "low"
    return "watch"


def primary_dimension_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.48
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
