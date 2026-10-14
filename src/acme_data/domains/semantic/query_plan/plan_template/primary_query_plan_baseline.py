"""Primary query plan baselines: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryQueryPlanBaselineStatus(StrEnum):
    """Where a primary query plan baseline is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryQueryPlanBaseline:
    """A primary query plan baseline. Its code is unique within a tenant."""

    code: str
    label: str
    active: bool
    summary: str
    threshold: float
    status: PrimaryQueryPlanBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryQueryPlanBaselineStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryQueryPlanBaselineStatus) -> bool:
        match self.status:
            case PrimaryQueryPlanBaselineStatus.DRAFT:
                match next_:
                    case PrimaryQueryPlanBaselineStatus.PENDING | PrimaryQueryPlanBaselineStatus.CLOSED:
                        return True
                return False
            case PrimaryQueryPlanBaselineStatus.PENDING:
                return next_ == PrimaryQueryPlanBaselineStatus.CLOSED
            case PrimaryQueryPlanBaselineStatus.ACTIVE:
                match next_:
                    case PrimaryQueryPlanBaselineStatus.CLOSED:
                        return True
                return False
            case PrimaryQueryPlanBaselineStatus.SUSPENDED:
                match next_:
                    case PrimaryQueryPlanBaselineStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryQueryPlanBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary query plan baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return self.threshold

    def copy(self) -> PrimaryQueryPlanBaseline:
        return PrimaryQueryPlanBaseline(
            code=self.code,
            label=self.label,
            active=self.active,
            summary=self.summary,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_query_plan_baseline(code: str, label: str) -> PrimaryQueryPlanBaseline:
    """Starts a primary query plan baseline in status draft."""
    return PrimaryQueryPlanBaseline(
        code=code,
        label=label,
        active=False,
        summary="",
        threshold=0.0,
        status=PrimaryQueryPlanBaselineStatus.DRAFT,
    )


class PrimaryQueryPlanBaselineRule(Protocol):
    """A rule a primary query plan baseline must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryQueryPlanBaseline) -> list[str]: ...


@dataclass
class PrimaryQueryPlanBaselineRequiredLabelRule:
    message: str

    def check(self, item: PrimaryQueryPlanBaseline) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryQueryPlanBaselineLabelLengthRule:
    max_length: int

    def check(self, item: PrimaryQueryPlanBaseline) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryQueryPlanBaselineRequiredCodeRule:
    message: str

    def check(self, item: PrimaryQueryPlanBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryQueryPlanBaselineRequiredSummaryRule:
    message: str

    def check(self, item: PrimaryQueryPlanBaseline) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryQueryPlanBaselineValidator:
    """Runs every rule of a primary query plan baseline."""

    rules: list[PrimaryQueryPlanBaselineRule]

    def validate(self, item: PrimaryQueryPlanBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryQueryPlanBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryQueryPlanBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_query_plan_baseline_validator() -> PrimaryQueryPlanBaselineValidator:
    return PrimaryQueryPlanBaselineValidator(
        rules=[PrimaryQueryPlanBaselineRequiredLabelRule(message="primary query plan baseline needs a value"), PrimaryQueryPlanBaselineLabelLengthRule(max_length=80), PrimaryQueryPlanBaselineRequiredCodeRule(message="primary query plan baseline needs this field"), PrimaryQueryPlanBaselineRequiredSummaryRule(message="primary query plan baseline needs this field")],
    )


@dataclass
class PrimaryQueryPlanBaselineReport:
    """Totals of primary query plan baselines by label."""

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


def build_primary_query_plan_baseline_report(
    title: str,
    items: list[PrimaryQueryPlanBaseline],
    clock: Clock,
) -> PrimaryQueryPlanBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryQueryPlanBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_primary_query_plan_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_query_plan_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def classify_primary_query_plan_baseline(score: float) -> str:
    """Names the band a primary query plan baseline score falls in."""
    if score < 23.2:
        return "watch"
    if score < 23.2:
        return "ok"
    if score < 45.9:
        return "minimal"
    return "critical"


def probe_primary_query_plan_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-query-plan-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
