"""Batched throttle variances: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedThrottleVarianceStatus(StrEnum):
    """Where a batched throttle variance is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BatchedThrottleVariance:
    """One batched throttle variance, with what the planners need to act on it."""

    code: str
    name: str
    summary: str
    watermark: int
    null_ratio: float
    minimum: float
    status: BatchedThrottleVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedThrottleVarianceStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BatchedThrottleVarianceStatus) -> bool:
        match self.status:
            case BatchedThrottleVarianceStatus.PROPOSED:
                match next_:
                    case BatchedThrottleVarianceStatus.APPROVED:
                        return True
                return False
            case BatchedThrottleVarianceStatus.APPROVED:
                return next_ == BatchedThrottleVarianceStatus.WITHDRAWN
            case BatchedThrottleVarianceStatus.REJECTED:
                return next_ == BatchedThrottleVarianceStatus.WITHDRAWN
        return False

    def move_to(self, next_: BatchedThrottleVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched throttle variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'batched throttle variance'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.watermark) - self.null_ratio, 2)

    def copy(self) -> BatchedThrottleVariance:
        return BatchedThrottleVariance(
            code=self.code,
            name=self.name,
            summary=self.summary,
            watermark=self.watermark,
            null_ratio=self.null_ratio,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_throttle_variance(code: str, name: str) -> BatchedThrottleVariance:
    """Starts a batched throttle variance in status proposed."""
    return BatchedThrottleVariance(
        code=code,
        name=name,
        summary="",
        watermark=0,
        null_ratio=0.0,
        minimum=0.0,
        status=BatchedThrottleVarianceStatus.PROPOSED,
    )


class BatchedThrottleVarianceRule(Protocol):
    """A rule a batched throttle variance must pass. Check returns its problems, or none."""

    def check(self, item: BatchedThrottleVariance) -> list[str]: ...


@dataclass
class BatchedThrottleVarianceCodePrefixRule:
    prefix: str

    def check(self, item: BatchedThrottleVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedThrottleVarianceSummaryLengthRule:
    max_length: int

    def check(self, item: BatchedThrottleVariance) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedThrottleVarianceMinimumRangeRule:
    min: float
    max: float

    def check(self, item: BatchedThrottleVariance) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class BatchedThrottleVarianceNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: BatchedThrottleVariance) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class BatchedThrottleVarianceCodeLengthRule:
    max_length: int

    def check(self, item: BatchedThrottleVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedThrottleVarianceNameLengthRule:
    max_length: int

    def check(self, item: BatchedThrottleVariance) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedThrottleVarianceValidator:
    """Runs every rule of a batched throttle variance."""

    rules: list[BatchedThrottleVarianceRule]

    def validate(self, item: BatchedThrottleVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedThrottleVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedThrottleVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_throttle_variance_validator() -> BatchedThrottleVarianceValidator:
    return BatchedThrottleVarianceValidator(
        rules=[BatchedThrottleVarianceCodePrefixRule(prefix="OPS"), BatchedThrottleVarianceSummaryLengthRule(max_length=86400), BatchedThrottleVarianceMinimumRangeRule(min=9.5, max=2092.9), BatchedThrottleVarianceNullRatioRangeRule(min=1.7, max=2618.0), BatchedThrottleVarianceCodeLengthRule(max_length=32), BatchedThrottleVarianceNameLengthRule(max_length=120)],
    )


class BatchedThrottleVarianceAdjuster(Protocol):
    """One step of the batched throttle variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedThrottleVariance, value: float) -> float: ...


@dataclass
class BatchedThrottleVarianceNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: BatchedThrottleVariance, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class TieredBatchedThrottleVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedThrottleVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapBatchedThrottleVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedThrottleVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class BatchedThrottleVarianceEngine:
    """Runs the batched throttle variance steps in order and keeps a trace of each."""

    steps: list[BatchedThrottleVarianceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedThrottleVariance) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[BatchedThrottleVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_throttle_variance_engine() -> BatchedThrottleVarianceEngine:
    return BatchedThrottleVarianceEngine(
        steps=[BatchedThrottleVarianceNullRatioOffsetAdjuster(weight=0.67), TieredBatchedThrottleVarianceAdjuster(bounds=[2756.0, 4924.0], rates=[1.07, 1.12]), CapBatchedThrottleVarianceAdjuster(cap=40187.0)],
        trace=[],
        floor=4.8,
        ceiling=75337.1,
    )


@dataclass
class BatchedThrottleVarianceView:
    """How screens and exports show a batched throttle variance."""

    code_text: str
    name: str
    summary: str
    watermark: str
    null_ratio_text: str
    minimum_text: str
    status_label: str


def to_batched_throttle_variance_view(item: BatchedThrottleVariance) -> BatchedThrottleVarianceView:
    return BatchedThrottleVarianceView(
        code_text=item.code,
        name=truncate(item.name, 64),
        summary=item.summary,
        watermark=str(item.watermark),
        null_ratio_text=format(item.null_ratio, ".2f"),
        minimum_text=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_batched_throttle_variance_views(items: list[BatchedThrottleVariance]) -> list[BatchedThrottleVarianceView]:
    views: list[BatchedThrottleVarianceView] = []
    for item in items:
        views.append(to_batched_throttle_variance_view(item))
    return views


def sum_batched_throttle_variance_view(view: BatchedThrottleVarianceView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_minimum = float(view.minimum_text)
    return float(parsed_watermark) + parsed_null_ratio + parsed_minimum


@dataclass
class BatchedThrottleVarianceReport:
    """Totals of batched throttle variances by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_batched_throttle_variance_report(
    title: str,
    items: list[BatchedThrottleVariance],
    clock: Clock,
) -> BatchedThrottleVarianceReport:
    groups: dict[str, list[BatchedThrottleVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedThrottleVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return BatchedThrottleVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_batched_throttle_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_batched_throttle_variance_code(code: str) -> str:
    """Puts a batched throttle variance code in its canonical BTV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BTV-"):
        return clean
    return f"BTV-{clean.replace(' ', '-')}"


def classify_batched_throttle_variance(score: float) -> str:
    """Names the band a batched throttle variance score falls in."""
    if score < 14.0:
        return "critical"
    if score < 96.4:
        return "medium"
    return "low"
