"""Batched schema estimates: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedSchemaEstimateStatus(StrEnum):
    """Where a batched schema estimate is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class BatchedSchemaEstimate:
    """A batched schema estimate. Its code is unique within a tenant."""

    code: str
    title: str
    ceiling: float
    priority: int
    drift: float
    bytes_scanned: int
    visible: bool
    status: BatchedSchemaEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedSchemaEstimateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: BatchedSchemaEstimateStatus) -> bool:
        match self.status:
            case BatchedSchemaEstimateStatus.OPEN:
                return next_ == BatchedSchemaEstimateStatus.IN_REVIEW or next_ == BatchedSchemaEstimateStatus.REOPENED
            case BatchedSchemaEstimateStatus.IN_REVIEW:
                match next_:
                    case BatchedSchemaEstimateStatus.RESOLVED | BatchedSchemaEstimateStatus.REOPENED:
                        return True
                return False
            case BatchedSchemaEstimateStatus.RESOLVED:
                match next_:
                    case BatchedSchemaEstimateStatus.ARCHIVED:
                        return True
                return False
            case BatchedSchemaEstimateStatus.REOPENED:
                match next_:
                    case BatchedSchemaEstimateStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedSchemaEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched schema estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_value(self) -> float:
        return round(self.ceiling + float(self.priority), 2)

    def copy(self) -> BatchedSchemaEstimate:
        return BatchedSchemaEstimate(
            code=self.code,
            title=self.title,
            ceiling=self.ceiling,
            priority=self.priority,
            drift=self.drift,
            bytes_scanned=self.bytes_scanned,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_schema_estimate(code: str, title: str) -> BatchedSchemaEstimate:
    """Starts a batched schema estimate in status open."""
    return BatchedSchemaEstimate(
        code=code,
        title=title,
        ceiling=0.0,
        priority=0,
        drift=0.0,
        bytes_scanned=0,
        visible=False,
        status=BatchedSchemaEstimateStatus.OPEN,
    )


class BatchedSchemaEstimateRule(Protocol):
    """A rule a batched schema estimate must pass. Check returns its problems, or none."""

    def check(self, item: BatchedSchemaEstimate) -> list[str]: ...


@dataclass
class BatchedSchemaEstimateTitleLengthRule:
    max_length: int

    def check(self, item: BatchedSchemaEstimate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedSchemaEstimateRequiredTitleRule:
    message: str

    def check(self, item: BatchedSchemaEstimate) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedSchemaEstimateRequiredCodeRule:
    message: str

    def check(self, item: BatchedSchemaEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedSchemaEstimateValidator:
    """Runs every rule of a batched schema estimate."""

    rules: list[BatchedSchemaEstimateRule]

    def validate(self, item: BatchedSchemaEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedSchemaEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedSchemaEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_schema_estimate_validator() -> BatchedSchemaEstimateValidator:
    return BatchedSchemaEstimateValidator(
        rules=[BatchedSchemaEstimateTitleLengthRule(max_length=86400), BatchedSchemaEstimateRequiredTitleRule(message="batched schema estimate needs a value"), BatchedSchemaEstimateRequiredCodeRule(message="batched schema estimate needs a value")],
    )


@dataclass
class BatchedSchemaEstimateReport:
    """Totals of batched schema estimates by title."""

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


def build_batched_schema_estimate_report(
    title: str,
    items: list[BatchedSchemaEstimate],
    clock: Clock,
) -> BatchedSchemaEstimateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return BatchedSchemaEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def batched_schema_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def batched_schema_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.7
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def batched_schema_estimate_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
