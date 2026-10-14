"""Legacy experiment batches: the record, its validation rules, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyExperimentBatchStatus(StrEnum):
    """Where a legacy experiment batch is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LegacyExperimentBatch:
    """The record of a legacy experiment batch and its current status."""

    code: str
    title: str
    capacity: int
    archived: bool
    watermark: int
    maximum: float
    grace_days: int
    dataset_id: str
    starts_at: int
    status: LegacyExperimentBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyExperimentBatchStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LegacyExperimentBatchStatus) -> bool:
        match self.status:
            case LegacyExperimentBatchStatus.OPEN:
                return next_ == LegacyExperimentBatchStatus.IN_REVIEW or next_ == LegacyExperimentBatchStatus.ARCHIVED
            case LegacyExperimentBatchStatus.IN_REVIEW:
                return next_ == LegacyExperimentBatchStatus.ARCHIVED
            case LegacyExperimentBatchStatus.RESOLVED:
                return next_ == LegacyExperimentBatchStatus.ARCHIVED
            case LegacyExperimentBatchStatus.REOPENED:
                match next_:
                    case LegacyExperimentBatchStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyExperimentBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy experiment batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_total(self) -> float:
        return round(self.maximum - float(self.capacity), 2)

    def copy(self) -> LegacyExperimentBatch:
        return LegacyExperimentBatch(
            code=self.code,
            title=self.title,
            capacity=self.capacity,
            archived=self.archived,
            watermark=self.watermark,
            maximum=self.maximum,
            grace_days=self.grace_days,
            dataset_id=self.dataset_id,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_experiment_batch(code: str, title: str) -> LegacyExperimentBatch:
    """Starts a legacy experiment batch in status open."""
    return LegacyExperimentBatch(
        code=code,
        title=title,
        capacity=0,
        archived=False,
        watermark=0,
        maximum=0.0,
        grace_days=0,
        dataset_id="",
        starts_at=0,
        status=LegacyExperimentBatchStatus.OPEN,
    )


class LegacyExperimentBatchRule(Protocol):
    """A rule a legacy experiment batch must pass. Check returns its problems, or none."""

    def check(self, item: LegacyExperimentBatch) -> list[str]: ...


@dataclass
class LegacyExperimentBatchArchivedGuardRule:
    limit: int

    def check(self, item: LegacyExperimentBatch) -> list[str]:
        if item.archived and item.capacity > self.limit:
            return [f"capacity {item.capacity} exceeds {self.limit} while archived"]
        return []


@dataclass
class LegacyExperimentBatchGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: LegacyExperimentBatch) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyExperimentBatchCodeLengthRule:
    max_length: int

    def check(self, item: LegacyExperimentBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyExperimentBatchRequiredDatasetIdRule:
    message: str

    def check(self, item: LegacyExperimentBatch) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyExperimentBatchValidator:
    """Runs every rule of a legacy experiment batch."""

    rules: list[LegacyExperimentBatchRule]

    def validate(self, item: LegacyExperimentBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyExperimentBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyExperimentBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_experiment_batch_validator() -> LegacyExperimentBatchValidator:
    return LegacyExperimentBatchValidator(
        rules=[LegacyExperimentBatchArchivedGuardRule(limit=1000), LegacyExperimentBatchGraceDaysRangeRule(min=32, max=3600), LegacyExperimentBatchCodeLengthRule(max_length=1000), LegacyExperimentBatchRequiredDatasetIdRule(message="legacy experiment batch needs this field")],
    )


@dataclass
class LegacyExperimentBatchReport:
    """Totals of legacy experiment batches by title."""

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


def build_legacy_experiment_batch_report(
    title: str,
    items: list[LegacyExperimentBatch],
    clock: Clock,
) -> LegacyExperimentBatchReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return LegacyExperimentBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_legacy_experiment_batch(score: float) -> str:
    """Names the band a legacy experiment batch score falls in."""
    if score < 26.3:
        return "low"
    if score < 31.1:
        return "high"
    if score < 33.5:
        return "elevated"
    return "medium"


def normalize_legacy_experiment_batch_code(code: str) -> str:
    """Puts a legacy experiment batch code in its canonical LEB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LEB-"):
        return clean
    return f"LEB-{clean.replace(' ', '-')}"
