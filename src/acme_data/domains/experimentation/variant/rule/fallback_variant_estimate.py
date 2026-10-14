"""Fallback variant estimates: the record, its validation rules, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.review.experiment_batch import (
    ExperimentBatch,
    classify_experiment_batch,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackVariantEstimateStatus(StrEnum):
    """Where a fallback variant estimate is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FallbackVariantEstimate:
    """A fallback variant estimate as the variant team keeps it."""

    code: str
    label: str
    grace_days: int
    tags: list[str]
    locale: str
    version: int
    threshold: float
    window_days: int
    attributes: dict[str, str]
    watermark: int
    summary: str
    status: FallbackVariantEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackVariantEstimateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FallbackVariantEstimateStatus) -> bool:
        match self.status:
            case FallbackVariantEstimateStatus.OPEN:
                return next_ == FallbackVariantEstimateStatus.REOPENED or next_ == FallbackVariantEstimateStatus.ARCHIVED
            case FallbackVariantEstimateStatus.IN_REVIEW:
                return next_ == FallbackVariantEstimateStatus.REOPENED or next_ == FallbackVariantEstimateStatus.ARCHIVED
            case FallbackVariantEstimateStatus.RESOLVED:
                match next_:
                    case FallbackVariantEstimateStatus.ARCHIVED:
                        return True
                return False
            case FallbackVariantEstimateStatus.REOPENED:
                match next_:
                    case FallbackVariantEstimateStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackVariantEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback variant estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_volume(self) -> float:
        return round(float(self.watermark) - float(self.grace_days), 2)

    def copy(self) -> FallbackVariantEstimate:
        return FallbackVariantEstimate(
            code=self.code,
            label=self.label,
            grace_days=self.grace_days,
            tags=self.tags,
            locale=self.locale,
            version=self.version,
            threshold=self.threshold,
            window_days=self.window_days,
            attributes=self.attributes,
            watermark=self.watermark,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_fallback_variant_estimate(code: str, label: str) -> FallbackVariantEstimate:
    """Starts a fallback variant estimate in status open."""
    return FallbackVariantEstimate(
        code=code,
        label=label,
        grace_days=0,
        tags=[],
        locale="",
        version=0,
        threshold=0.0,
        window_days=0,
        attributes={},
        watermark=0,
        summary="",
        status=FallbackVariantEstimateStatus.OPEN,
    )


class FallbackVariantEstimateRule(Protocol):
    """A rule a fallback variant estimate must pass. Check returns its problems, or none."""

    def check(self, item: FallbackVariantEstimate) -> list[str]: ...


@dataclass
class FallbackVariantEstimateRequiredCodeRule:
    message: str

    def check(self, item: FallbackVariantEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackVariantEstimateCodePrefixRule:
    prefix: str

    def check(self, item: FallbackVariantEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackVariantEstimateLabelLengthRule:
    max_length: int

    def check(self, item: FallbackVariantEstimate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackVariantEstimateValidator:
    """Runs every rule of a fallback variant estimate."""

    rules: list[FallbackVariantEstimateRule]

    def validate(self, item: FallbackVariantEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackVariantEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackVariantEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_variant_estimate_validator() -> FallbackVariantEstimateValidator:
    return FallbackVariantEstimateValidator(
        rules=[FallbackVariantEstimateRequiredCodeRule(message="fallback variant estimate needs this field"), FallbackVariantEstimateCodePrefixRule(prefix="Q"), FallbackVariantEstimateLabelLengthRule(max_length=120)],
    )


class FallbackVariantEstimateFactor(Protocol):
    """One step of the fallback variant estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackVariantEstimate, value: float) -> float: ...


@dataclass
class MinimumFallbackVariantEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackVariantEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LocaleFallbackVariantEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: FallbackVariantEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentFallbackVariantEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackVariantEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredFallbackVariantEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackVariantEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FallbackVariantEstimateEngine:
    """Runs the fallback variant estimate steps in order and keeps a trace of each."""

    steps: list[FallbackVariantEstimateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FallbackVariantEstimate) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[FallbackVariantEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_fallback_variant_estimate_engine() -> FallbackVariantEstimateEngine:
    return FallbackVariantEstimateEngine(
        steps=[MinimumFallbackVariantEstimateAdjuster(minimum=29.4), LocaleFallbackVariantEstimateAdjuster(factors={"north": 0.72}), PercentFallbackVariantEstimateAdjuster(percent=18.4), TieredFallbackVariantEstimateAdjuster(bounds=[1601.0, 4563.0], rates=[1.04, 0.86])],
        trace=[],
        floor=3.5,
        ceiling=26595.7,
    )


@dataclass
class FallbackVariantEstimateReport:
    """Totals of fallback variant estimates by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_fallback_variant_estimate_report(
    title: str,
    items: list[FallbackVariantEstimate],
    clock: Clock,
) -> FallbackVariantEstimateReport:
    groups: dict[str, list[FallbackVariantEstimate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackVariantEstimate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return FallbackVariantEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def fallback_variant_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16693.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16693.0:
            break
        spent += amount
        accepted += 1
    return accepted


def fallback_variant_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def fallback_variant_estimate_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_experiment_batches_for_estimate(items: list[ExperimentBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_fallback_variant_estimates_from_batch(items: list[ExperimentBatch]) -> list[FallbackVariantEstimate]:
    out: list[FallbackVariantEstimate] = []
    for item in items:
        derived = new_fallback_variant_estimate(item.code + "-copy", item.label())
        out.append(derived)
    return out


def normalize_fallback_variant_estimate(item: FallbackVariantEstimate) -> str:
    return classify_experiment_batch(item.projected_volume())
