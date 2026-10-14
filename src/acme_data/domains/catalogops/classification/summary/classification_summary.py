"""Classification summaries: the record, its validation rules, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.domain_checkpoint.legacy_domain_forecast import (
    LegacyDomainForecast,
    legacy_domain_forecast_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ClassificationSummaryStatus(StrEnum):
    """Where a classification summary is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ClassificationSummary:
    """The record of a classification summary and its current status."""

    code: str
    title: str
    updated_at: int
    maximum: float
    sequence: int
    amount: float
    rate: float
    null_ratio: float
    status: ClassificationSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationSummaryStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ClassificationSummaryStatus) -> bool:
        match self.status:
            case ClassificationSummaryStatus.PROPOSED:
                match next_:
                    case ClassificationSummaryStatus.REJECTED | ClassificationSummaryStatus.WITHDRAWN:
                        return True
                return False
            case ClassificationSummaryStatus.APPROVED:
                match next_:
                    case ClassificationSummaryStatus.REJECTED | ClassificationSummaryStatus.WITHDRAWN:
                        return True
                return False
            case ClassificationSummaryStatus.REJECTED:
                return next_ == ClassificationSummaryStatus.WITHDRAWN
        return False

    def move_to(self, next_: ClassificationSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_total(self) -> float:
        return round(float(self.sequence) * self.amount, 2)

    def copy(self) -> ClassificationSummary:
        return ClassificationSummary(
            code=self.code,
            title=self.title,
            updated_at=self.updated_at,
            maximum=self.maximum,
            sequence=self.sequence,
            amount=self.amount,
            rate=self.rate,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_classification_summary(code: str, title: str) -> ClassificationSummary:
    """Starts a classification summary in status proposed."""
    return ClassificationSummary(
        code=code,
        title=title,
        updated_at=0,
        maximum=0.0,
        sequence=0,
        amount=0.0,
        rate=0.0,
        null_ratio=0.0,
        status=ClassificationSummaryStatus.PROPOSED,
    )


class ClassificationSummaryRule(Protocol):
    """A rule a classification summary must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationSummary) -> list[str]: ...


@dataclass
class ClassificationSummaryAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ClassificationSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is inconsistent"]
        return []


@dataclass
class ClassificationSummaryCodeLengthRule:
    max_length: int

    def check(self, item: ClassificationSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationSummaryMaximumRangeRule:
    min: float
    max: float

    def check(self, item: ClassificationSummary) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class ClassificationSummaryValidator:
    """Runs every rule of a classification summary."""

    rules: list[ClassificationSummaryRule]

    def validate(self, item: ClassificationSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ClassificationSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_summary_validator() -> ClassificationSummaryValidator:
    return ClassificationSummaryValidator(
        rules=[ClassificationSummaryAllowedTitleRule(allowed=[]), ClassificationSummaryCodeLengthRule(max_length=32), ClassificationSummaryMaximumRangeRule(min=2.9, max=3833.9)],
    )


class ClassificationSummaryFactor(Protocol):
    """One step of the classification summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ClassificationSummary, value: float) -> float: ...


@dataclass
class TieredClassificationSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ClassificationSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingClassificationSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ClassificationSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ClassificationSummaryRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: ClassificationSummary, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class PercentClassificationSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ClassificationSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumClassificationSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ClassificationSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedClassificationSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ClassificationSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ClassificationSummaryEngine:
    """Runs the classification summary steps in order and keeps a trace of each."""

    steps: list[ClassificationSummaryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ClassificationSummary) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[ClassificationSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_classification_summary_engine(flags: Registry) -> ClassificationSummaryEngine:
    return ClassificationSummaryEngine(
        steps=[TieredClassificationSummaryAdjuster(bounds=[3344.0, 7391.0], rates=[0.98, 0.96]), RoundingClassificationSummaryAdjuster(step=5.0), ClassificationSummaryRateOffsetAdjuster(weight=1.03), PercentClassificationSummaryAdjuster(percent=-10.1), MinimumClassificationSummaryAdjuster(minimum=29.8), FlaggedClassificationSummaryAdjuster(flags=flags, flag="classification-summary-scheduled", percent=-1.4)],
        trace=[],
        floor=3.3,
        ceiling=45206.5,
    )


@dataclass
class ClassificationSummaryReport:
    """Totals of classification summaries by title."""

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


def build_classification_summary_report(
    title: str,
    items: list[ClassificationSummary],
    clock: Clock,
) -> ClassificationSummaryReport:
    groups: dict[str, list[ClassificationSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ClassificationSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return ClassificationSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classification_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def normalize_classification_summary_code(code: str) -> str:
    """Puts a classification summary code in its canonical CS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CS-"):
        return clean
    return f"CS-{clean.replace(' ', '-')}"


def merge_classification_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_legacy_domain_forecasts_for_summary(items: list[LegacyDomainForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_classification_summaries_from_forecast(items: list[LegacyDomainForecast]) -> list[ClassificationSummary]:
    out: list[ClassificationSummary] = []
    for item in items:
        derived = new_classification_summary(item.code + "-plan", item.label())
        out.append(derived)
    return out


def balance_classification_summary(item: ClassificationSummary) -> str:
    return legacy_domain_forecast_bucket(item.effective_total())
