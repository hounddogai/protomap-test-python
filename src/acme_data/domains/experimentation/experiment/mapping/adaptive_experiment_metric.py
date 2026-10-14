"""Adaptive experiment metrics: the record, its validation rules, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.exposure_template.rolling_exposure_template import (
    rolling_exposure_template_bucket,
)
from acme_data.domains.experimentation.exposure.exposure_template.scheduled_exposure_bundle import (
    ScheduledExposureBundle,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class AdaptiveExperimentMetricStatus(StrEnum):
    """Where a adaptive experiment metric is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class AdaptiveExperimentMetric:
    """A adaptive experiment metric. Its code is unique within a tenant."""

    code: str
    title: str
    channel: str
    watermark: int
    segment: str
    dataset_id: str
    notes: str
    status: AdaptiveExperimentMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveExperimentMetricStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveExperimentMetricStatus) -> bool:
        match self.status:
            case AdaptiveExperimentMetricStatus.NEW:
                match next_:
                    case AdaptiveExperimentMetricStatus.QUEUED | AdaptiveExperimentMetricStatus.DONE:
                        return True
                return False
            case AdaptiveExperimentMetricStatus.QUEUED:
                return next_ == AdaptiveExperimentMetricStatus.DONE or next_ == AdaptiveExperimentMetricStatus.FAILED
            case AdaptiveExperimentMetricStatus.RUNNING:
                return next_ == AdaptiveExperimentMetricStatus.DONE or next_ == AdaptiveExperimentMetricStatus.FAILED
            case AdaptiveExperimentMetricStatus.DONE:
                return next_ == AdaptiveExperimentMetricStatus.FAILED
        return False

    def move_to(self, next_: AdaptiveExperimentMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive experiment metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return float(self.watermark)

    def copy(self) -> AdaptiveExperimentMetric:
        return AdaptiveExperimentMetric(
            code=self.code,
            title=self.title,
            channel=self.channel,
            watermark=self.watermark,
            segment=self.segment,
            dataset_id=self.dataset_id,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_adaptive_experiment_metric(code: str, title: str) -> AdaptiveExperimentMetric:
    """Starts a adaptive experiment metric in status new."""
    return AdaptiveExperimentMetric(
        code=code,
        title=title,
        channel="",
        watermark=0,
        segment="",
        dataset_id="",
        notes="",
        status=AdaptiveExperimentMetricStatus.NEW,
    )


class AdaptiveExperimentMetricRule(Protocol):
    """A rule a adaptive experiment metric must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveExperimentMetric) -> list[str]: ...


@dataclass
class AdaptiveExperimentMetricCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveExperimentMetric) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveExperimentMetricAllowedChannelRule:
    allowed: list[str]

    def check(self, item: AdaptiveExperimentMetric) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is missing"]
        return []


@dataclass
class AdaptiveExperimentMetricWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveExperimentMetric) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveExperimentMetricSegmentLengthRule:
    max_length: int

    def check(self, item: AdaptiveExperimentMetric) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveExperimentMetricRequiredTitleRule:
    message: str

    def check(self, item: AdaptiveExperimentMetric) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveExperimentMetricChannelLengthRule:
    max_length: int

    def check(self, item: AdaptiveExperimentMetric) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveExperimentMetricValidator:
    """Runs every rule of a adaptive experiment metric."""

    rules: list[AdaptiveExperimentMetricRule]

    def validate(self, item: AdaptiveExperimentMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveExperimentMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveExperimentMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_experiment_metric_validator() -> AdaptiveExperimentMetricValidator:
    return AdaptiveExperimentMetricValidator(
        rules=[AdaptiveExperimentMetricCodeLengthRule(max_length=1000), AdaptiveExperimentMetricAllowedChannelRule(allowed=["scheduled", "scheduled"]), AdaptiveExperimentMetricWatermarkRangeRule(min=120, max=1000), AdaptiveExperimentMetricSegmentLengthRule(max_length=64), AdaptiveExperimentMetricRequiredTitleRule(message="adaptive experiment metric needs an entry"), AdaptiveExperimentMetricChannelLengthRule(max_length=16)],
    )


class AdaptiveExperimentMetricAdjuster(Protocol):
    """One step of the adaptive experiment metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveExperimentMetric, value: float) -> float: ...


@dataclass
class MinimumAdaptiveExperimentMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveExperimentMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredAdaptiveExperimentMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveExperimentMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedAdaptiveExperimentMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveExperimentMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAdaptiveExperimentMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveExperimentMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveExperimentMetricEngine:
    """Runs the adaptive experiment metric steps in order and keeps a trace of each."""

    steps: list[AdaptiveExperimentMetricAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveExperimentMetric) -> float:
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

    def evaluate_all(self, items: list[AdaptiveExperimentMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_experiment_metric_engine(flags: Registry) -> AdaptiveExperimentMetricEngine:
    return AdaptiveExperimentMetricEngine(
        steps=[MinimumAdaptiveExperimentMetricAdjuster(minimum=25.1), TieredAdaptiveExperimentMetricAdjuster(bounds=[1684.0, 3941.0, 8615.0, 9349.0], rates=[1.11, 1.01, 1.19, 1.16]), FlaggedAdaptiveExperimentMetricAdjuster(flags=flags, flag="adaptive-experiment-metric-manual", percent=2.6), RoundingAdaptiveExperimentMetricAdjuster(step=0.05)],
        trace=[],
        floor=4.1,
        ceiling=72427.3,
    )


@dataclass
class AdaptiveExperimentMetricView:
    """How screens and exports show a adaptive experiment metric."""

    code: str
    title_text: str
    channel: str
    watermark: str
    segment: str
    dataset_id: str
    notes: str
    status_label: str


def to_adaptive_experiment_metric_view(item: AdaptiveExperimentMetric) -> AdaptiveExperimentMetricView:
    return AdaptiveExperimentMetricView(
        code=item.code,
        title_text=truncate(item.title, 80),
        channel=truncate(item.channel, 64),
        watermark=str(item.watermark),
        segment=truncate(item.segment, 40),
        dataset_id=item.dataset_id,
        notes=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_experiment_metric_views(
    items: list[AdaptiveExperimentMetric],
) -> list[AdaptiveExperimentMetricView]:
    views: list[AdaptiveExperimentMetricView] = []
    for item in items:
        views.append(to_adaptive_experiment_metric_view(item))
    return views


def sum_adaptive_experiment_metric_view(view: AdaptiveExperimentMetricView) -> float:
    parsed_watermark = int(view.watermark)
    return float(parsed_watermark)


def normalize_adaptive_experiment_metric_code(code: str) -> str:
    """Puts a adaptive experiment metric code in its canonical AEM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AEM-"):
        return clean
    return f"AEM-{clean.replace(' ', '-')}"


def adaptive_experiment_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 80468.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 80468.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_adaptive_experiment_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_adaptive_experiment_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-experiment-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_scheduled_exposure_bundles_for_metric(items: list[ScheduledExposureBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_adaptive_experiment_metrics_from_bundle(
    items: list[ScheduledExposureBundle],
) -> list[AdaptiveExperimentMetric]:
    out: list[AdaptiveExperimentMetric] = []
    for item in items:
        derived = new_adaptive_experiment_metric(item.code + "-next", item.label())
        out.append(derived)
    return out


def summarize_adaptive_experiment_metric(item: AdaptiveExperimentMetric) -> str:
    return rolling_exposure_template_bucket(item.measured_value())
