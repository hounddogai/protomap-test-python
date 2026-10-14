"""Guardrail variances: the record, its validation rules, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.mapping.adaptive_analysis_mapping import AdaptiveAnalysisMapping
from acme_data.domains.experimentation.analysis.mapping.seasonal_analysis_policy import (
    seasonal_analysis_policy_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GuardrailVarianceStatus(StrEnum):
    """Where a guardrail variance is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GuardrailVariance:
    """A guardrail variance as the guardrail team keeps it."""

    code: str
    title: str
    capacity: int
    summary: str
    category: str
    column: str
    status: GuardrailVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailVarianceStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GuardrailVarianceStatus) -> bool:
        match self.status:
            case GuardrailVarianceStatus.PROPOSED:
                match next_:
                    case GuardrailVarianceStatus.APPROVED | GuardrailVarianceStatus.WITHDRAWN:
                        return True
                return False
            case GuardrailVarianceStatus.APPROVED:
                return next_ == GuardrailVarianceStatus.REJECTED
            case GuardrailVarianceStatus.REJECTED:
                return next_ == GuardrailVarianceStatus.WITHDRAWN
        return False

    def move_to(self, next_: GuardrailVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.capacity)

    def copy(self) -> GuardrailVariance:
        return GuardrailVariance(
            code=self.code,
            title=self.title,
            capacity=self.capacity,
            summary=self.summary,
            category=self.category,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_guardrail_variance(code: str, title: str) -> GuardrailVariance:
    """Starts a guardrail variance in status proposed."""
    return GuardrailVariance(
        code=code,
        title=title,
        capacity=0,
        summary="",
        category="",
        column="",
        status=GuardrailVarianceStatus.PROPOSED,
    )


class GuardrailVarianceRule(Protocol):
    """A rule a guardrail variance must pass. Check returns its problems, or none."""

    def check(self, item: GuardrailVariance) -> list[str]: ...


@dataclass
class GuardrailVarianceSummaryLengthRule:
    max_length: int

    def check(self, item: GuardrailVariance) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailVarianceRequiredSummaryRule:
    message: str

    def check(self, item: GuardrailVariance) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailVarianceCodePrefixRule:
    prefix: str

    def check(self, item: GuardrailVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GuardrailVarianceAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: GuardrailVariance) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is too long"]
        return []


@dataclass
class GuardrailVarianceTitleLengthRule:
    max_length: int

    def check(self, item: GuardrailVariance) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailVarianceCategoryLengthRule:
    max_length: int

    def check(self, item: GuardrailVariance) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailVarianceValidator:
    """Runs every rule of a guardrail variance."""

    rules: list[GuardrailVarianceRule]

    def validate(self, item: GuardrailVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GuardrailVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GuardrailVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_guardrail_variance_validator() -> GuardrailVarianceValidator:
    return GuardrailVarianceValidator(
        rules=[GuardrailVarianceSummaryLengthRule(max_length=64), GuardrailVarianceRequiredSummaryRule(message="guardrail variance needs a value"), GuardrailVarianceCodePrefixRule(prefix="X"), GuardrailVarianceAllowedSummaryRule(allowed=["tiered", "adaptive"]), GuardrailVarianceTitleLengthRule(max_length=120), GuardrailVarianceCategoryLengthRule(max_length=16)],
    )


class GuardrailVarianceModifier(Protocol):
    """One step of the guardrail variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GuardrailVariance, value: float) -> float: ...


@dataclass
class RoundingGuardrailVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GuardrailVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentGuardrailVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GuardrailVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapGuardrailVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GuardrailVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumGuardrailVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GuardrailVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedGuardrailVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GuardrailVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredGuardrailVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GuardrailVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GuardrailVarianceEngine:
    """Runs the guardrail variance steps in order and keeps a trace of each."""

    steps: list[GuardrailVarianceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GuardrailVariance) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[GuardrailVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_guardrail_variance_engine(flags: Registry) -> GuardrailVarianceEngine:
    return GuardrailVarianceEngine(
        steps=[RoundingGuardrailVarianceAdjuster(step=0.25), PercentGuardrailVarianceAdjuster(percent=-15.2), CapGuardrailVarianceAdjuster(cap=23516.0), MinimumGuardrailVarianceAdjuster(minimum=46.3), FlaggedGuardrailVarianceAdjuster(flags=flags, flag="guardrail-variance-manual", percent=-2.7), TieredGuardrailVarianceAdjuster(bounds=[229.0, 2018.0], rates=[1.07, 1.17])],
        trace=[],
        floor=4.9,
        ceiling=51534.9,
    )


@dataclass
class GuardrailVarianceView:
    """How screens and exports show a guardrail variance."""

    code: str
    title: str
    capacity: str
    summary: str
    category: str
    column: str
    status_label: str


def to_guardrail_variance_view(item: GuardrailVariance) -> GuardrailVarianceView:
    return GuardrailVarianceView(
        code=item.code,
        title=truncate(item.title, 64),
        capacity=str(item.capacity),
        summary=truncate(item.summary, 64),
        category=item.category,
        column=truncate(item.column, 120),
        status_label=f"{item.status}".upper(),
    )


def to_guardrail_variance_views(items: list[GuardrailVariance]) -> list[GuardrailVarianceView]:
    views: list[GuardrailVarianceView] = []
    for item in items:
        views.append(to_guardrail_variance_view(item))
    return views


def sum_guardrail_variance_view(view: GuardrailVarianceView) -> float:
    parsed_capacity = int(view.capacity)
    return float(parsed_capacity)


@dataclass
class GuardrailVarianceReport:
    """Totals of guardrail variances by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_guardrail_variance_report(
    title: str,
    items: list[GuardrailVariance],
    clock: Clock,
) -> GuardrailVarianceReport:
    groups: dict[str, list[GuardrailVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GuardrailVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return GuardrailVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def guardrail_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def classify_guardrail_variance(score: float) -> str:
    """Names the band a guardrail variance score falls in."""
    if score < 8.8:
        return "watch"
    if score < 48.7:
        return "high"
    return "critical"


def summarize_adaptive_analysis_mappings_for_variance(items: list[AdaptiveAnalysisMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_guardrail_variances_from_mapping(items: list[AdaptiveAnalysisMapping]) -> list[GuardrailVariance]:
    out: list[GuardrailVariance] = []
    for item in items:
        derived = new_guardrail_variance(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def derive_guardrail_variance(item: GuardrailVariance) -> str:
    return seasonal_analysis_policy_bucket(item.measured_value())
