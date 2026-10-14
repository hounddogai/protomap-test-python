"""Evaluation estimates: the record, its validation rules, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.exception.evaluation_agreement import (
    EvaluationAgreement,
    classify_evaluation_agreement,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class EvaluationEstimateStatus(StrEnum):
    """Where a evaluation estimate is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class EvaluationEstimate:
    """The record of a evaluation estimate and its current status."""

    code: str
    title: str
    batch_size: int
    description: str
    active: bool
    status: EvaluationEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationEstimateStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: EvaluationEstimateStatus) -> bool:
        match self.status:
            case EvaluationEstimateStatus.NEW:
                return next_ == EvaluationEstimateStatus.FAILED
            case EvaluationEstimateStatus.QUEUED:
                return next_ == EvaluationEstimateStatus.FAILED
            case EvaluationEstimateStatus.RUNNING:
                return next_ == EvaluationEstimateStatus.DONE or next_ == EvaluationEstimateStatus.FAILED
            case EvaluationEstimateStatus.DONE:
                return next_ == EvaluationEstimateStatus.FAILED
        return False

    def move_to(self, next_: EvaluationEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'evaluation estimate'} {self.code}"

    def measured_value(self) -> float:
        return float(self.batch_size)

    def copy(self) -> EvaluationEstimate:
        return EvaluationEstimate(
            code=self.code,
            title=self.title,
            batch_size=self.batch_size,
            description=self.description,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_evaluation_estimate(code: str, title: str) -> EvaluationEstimate:
    """Starts a evaluation estimate in status new."""
    return EvaluationEstimate(
        code=code,
        title=title,
        batch_size=0,
        description="",
        active=False,
        status=EvaluationEstimateStatus.NEW,
    )


class EvaluationEstimateRule(Protocol):
    """A rule a evaluation estimate must pass. Check returns its problems, or none."""

    def check(self, item: EvaluationEstimate) -> list[str]: ...


@dataclass
class EvaluationEstimateRequiredDescriptionRule:
    message: str

    def check(self, item: EvaluationEstimate) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationEstimateBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: EvaluationEstimate) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class EvaluationEstimateAllowedCodeRule:
    allowed: list[str]

    def check(self, item: EvaluationEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class EvaluationEstimateRequiredCodeRule:
    message: str

    def check(self, item: EvaluationEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationEstimateValidator:
    """Runs every rule of a evaluation estimate."""

    rules: list[EvaluationEstimateRule]

    def validate(self, item: EvaluationEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: EvaluationEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[EvaluationEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_evaluation_estimate_validator() -> EvaluationEstimateValidator:
    return EvaluationEstimateValidator(
        rules=[EvaluationEstimateRequiredDescriptionRule(message="evaluation estimate needs an entry"), EvaluationEstimateBatchSizeRangeRule(min=32, max=120), EvaluationEstimateAllowedCodeRule(allowed=[]), EvaluationEstimateRequiredCodeRule(message="evaluation estimate needs this field")],
    )


@dataclass
class EvaluationEstimateView:
    """How screens and exports show a evaluation estimate."""

    code_text: str
    title: str
    batch_size: str
    description: str
    active: str
    status_label: str


def to_evaluation_estimate_view(item: EvaluationEstimate) -> EvaluationEstimateView:
    return EvaluationEstimateView(
        code_text=truncate(item.code, 120),
        title=item.title,
        batch_size=str(item.batch_size),
        description=item.description,
        active=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_evaluation_estimate_views(items: list[EvaluationEstimate]) -> list[EvaluationEstimateView]:
    views: list[EvaluationEstimateView] = []
    for item in items:
        views.append(to_evaluation_estimate_view(item))
    return views


def sum_evaluation_estimate_view(view: EvaluationEstimateView) -> float:
    parsed_batch_size = int(view.batch_size)
    return float(parsed_batch_size)


@dataclass
class EvaluationEstimateReport:
    """Totals of evaluation estimates by title."""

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


def build_evaluation_estimate_report(
    title: str,
    items: list[EvaluationEstimate],
    clock: Clock,
) -> EvaluationEstimateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return EvaluationEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def evaluation_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def merge_evaluation_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_evaluation_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("evaluation-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_evaluation_agreements_for_estimate(items: list[EvaluationAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_evaluation_estimates_from_agreement(items: list[EvaluationAgreement]) -> list[EvaluationEstimate]:
    out: list[EvaluationEstimate] = []
    for item in items:
        derived = new_evaluation_estimate(item.code + "-copy", item.label())
        out.append(derived)
    return out


def reconcile_evaluation_estimate(item: EvaluationEstimate) -> str:
    return classify_evaluation_agreement(item.measured_value())
