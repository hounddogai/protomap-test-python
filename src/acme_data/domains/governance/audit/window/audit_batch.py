"""Audit batches: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AuditBatchStatus(StrEnum):
    """Where a audit batch is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AuditBatch:
    """A audit batch as the audit team keeps it."""

    code: str
    title: str
    external_ref: str
    country: str
    score: float
    feature_name: str
    watermark: int
    model_id: str
    status: AuditBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditBatchStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AuditBatchStatus) -> bool:
        match self.status:
            case AuditBatchStatus.CREATED:
                match next_:
                    case AuditBatchStatus.VALIDATED | AuditBatchStatus.PUBLISHED:
                        return True
                return False
            case AuditBatchStatus.VALIDATED:
                match next_:
                    case AuditBatchStatus.PUBLISHED | AuditBatchStatus.RETIRED:
                        return True
                return False
            case AuditBatchStatus.PUBLISHED:
                match next_:
                    case AuditBatchStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AuditBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'audit batch'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.watermark) - self.score, 2)

    def copy(self) -> AuditBatch:
        return AuditBatch(
            code=self.code,
            title=self.title,
            external_ref=self.external_ref,
            country=self.country,
            score=self.score,
            feature_name=self.feature_name,
            watermark=self.watermark,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_audit_batch(code: str, title: str) -> AuditBatch:
    """Starts a audit batch in status created."""
    return AuditBatch(
        code=code,
        title=title,
        external_ref="",
        country="",
        score=0.0,
        feature_name="",
        watermark=0,
        model_id="",
        status=AuditBatchStatus.CREATED,
    )


class AuditBatchRule(Protocol):
    """A rule a audit batch must pass. Check returns its problems, or none."""

    def check(self, item: AuditBatch) -> list[str]: ...


@dataclass
class AuditBatchCountryLengthRule:
    max_length: int

    def check(self, item: AuditBatch) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditBatchTitleLengthRule:
    max_length: int

    def check(self, item: AuditBatch) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditBatchWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: AuditBatch) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AuditBatchExternalRefLengthRule:
    max_length: int

    def check(self, item: AuditBatch) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditBatchValidator:
    """Runs every rule of a audit batch."""

    rules: list[AuditBatchRule]

    def validate(self, item: AuditBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AuditBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_batch_validator() -> AuditBatchValidator:
    return AuditBatchValidator(
        rules=[AuditBatchCountryLengthRule(max_length=255), AuditBatchTitleLengthRule(max_length=1000), AuditBatchWatermarkRangeRule(min=64, max=120), AuditBatchExternalRefLengthRule(max_length=255)],
    )


class AuditBatchStep(Protocol):
    """One step of the audit batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AuditBatch, value: float) -> float: ...


@dataclass
class RoundingAuditBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AuditBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumAuditBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AuditBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AuditBatchScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: AuditBatch, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class AuditBatchEngine:
    """Runs the audit batch steps in order and keeps a trace of each."""

    steps: list[AuditBatchStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AuditBatch) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AuditBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_audit_batch_engine() -> AuditBatchEngine:
    return AuditBatchEngine(
        steps=[RoundingAuditBatchAdjuster(step=5.0), MinimumAuditBatchAdjuster(minimum=24.0), AuditBatchScoreOffsetAdjuster(weight=0.66)],
        trace=[],
        floor=2.8,
        ceiling=10856.5,
    )


@dataclass
class AuditBatchView:
    """How screens and exports show a audit batch."""

    code_text: str
    title: str
    external_ref: str
    country: str
    score: str
    feature_name: str
    watermark: str
    model_id: str
    status_label: str


def to_audit_batch_view(item: AuditBatch) -> AuditBatchView:
    return AuditBatchView(
        code_text=item.code,
        title=item.title,
        external_ref=truncate(item.external_ref, 40),
        country=item.country,
        score=format(item.score, ".2f"),
        feature_name=truncate(item.feature_name, 64),
        watermark=str(item.watermark),
        model_id=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_audit_batch_views(items: list[AuditBatch]) -> list[AuditBatchView]:
    views: list[AuditBatchView] = []
    for item in items:
        views.append(to_audit_batch_view(item))
    return views


def sum_audit_batch_view(view: AuditBatchView) -> float:
    parsed_score = float(view.score)
    parsed_watermark = int(view.watermark)
    return parsed_score + float(parsed_watermark)


@dataclass
class AuditBatchReport:
    """Totals of audit batches by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_audit_batch_report(title: str, items: list[AuditBatch], clock: Clock) -> AuditBatchReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return AuditBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_audit_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def audit_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def audit_batch_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
