"""Manual idle cluster metrics: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualIdleClusterMetricStatus(StrEnum):
    """Where a manual idle cluster metric is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualIdleClusterMetric:
    """A manual idle cluster metric as the idle cluster team keeps it."""

    code: str
    name: str
    job_id: str
    accuracy: float
    limit: int
    batch_size: int
    source: str
    ratio: float
    checksum: str
    status: ManualIdleClusterMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualIdleClusterMetricStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualIdleClusterMetricStatus) -> bool:
        match self.status:
            case ManualIdleClusterMetricStatus.NEW:
                return next_ == ManualIdleClusterMetricStatus.DONE
            case ManualIdleClusterMetricStatus.QUEUED:
                return next_ == ManualIdleClusterMetricStatus.RUNNING or next_ == ManualIdleClusterMetricStatus.FAILED
            case ManualIdleClusterMetricStatus.RUNNING:
                return next_ == ManualIdleClusterMetricStatus.DONE or next_ == ManualIdleClusterMetricStatus.FAILED
            case ManualIdleClusterMetricStatus.DONE:
                return next_ == ManualIdleClusterMetricStatus.FAILED
        return False

    def move_to(self, next_: ManualIdleClusterMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual idle cluster metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_load(self) -> float:
        return round(float(self.limit) * self.ratio, 2)

    def copy(self) -> ManualIdleClusterMetric:
        return ManualIdleClusterMetric(
            code=self.code,
            name=self.name,
            job_id=self.job_id,
            accuracy=self.accuracy,
            limit=self.limit,
            batch_size=self.batch_size,
            source=self.source,
            ratio=self.ratio,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_manual_idle_cluster_metric(code: str, name: str) -> ManualIdleClusterMetric:
    """Starts a manual idle cluster metric in status new."""
    return ManualIdleClusterMetric(
        code=code,
        name=name,
        job_id="",
        accuracy=0.0,
        limit=0,
        batch_size=0,
        source="",
        ratio=0.0,
        checksum="",
        status=ManualIdleClusterMetricStatus.NEW,
    )


class ManualIdleClusterMetricRule(Protocol):
    """A rule a manual idle cluster metric must pass. Check returns its problems, or none."""

    def check(self, item: ManualIdleClusterMetric) -> list[str]: ...


@dataclass
class ManualIdleClusterMetricRequiredJobIdRule:
    message: str

    def check(self, item: ManualIdleClusterMetric) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualIdleClusterMetricRatioRangeRule:
    min: float
    max: float

    def check(self, item: ManualIdleClusterMetric) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class ManualIdleClusterMetricJobIdLengthRule:
    max_length: int

    def check(self, item: ManualIdleClusterMetric) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualIdleClusterMetricRequiredSourceRule:
    message: str

    def check(self, item: ManualIdleClusterMetric) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualIdleClusterMetricSourceLengthRule:
    max_length: int

    def check(self, item: ManualIdleClusterMetric) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualIdleClusterMetricCodePrefixRule:
    prefix: str

    def check(self, item: ManualIdleClusterMetric) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualIdleClusterMetricValidator:
    """Runs every rule of a manual idle cluster metric."""

    rules: list[ManualIdleClusterMetricRule]

    def validate(self, item: ManualIdleClusterMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualIdleClusterMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualIdleClusterMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_idle_cluster_metric_validator() -> ManualIdleClusterMetricValidator:
    return ManualIdleClusterMetricValidator(
        rules=[ManualIdleClusterMetricRequiredJobIdRule(message="manual idle cluster metric needs this field"), ManualIdleClusterMetricRatioRangeRule(min=1.3, max=3429.9), ManualIdleClusterMetricJobIdLengthRule(max_length=86400), ManualIdleClusterMetricRequiredSourceRule(message="manual idle cluster metric needs this field"), ManualIdleClusterMetricSourceLengthRule(max_length=1000), ManualIdleClusterMetricCodePrefixRule(prefix="X")],
    )


class ManualIdleClusterMetricFactor(Protocol):
    """One step of the manual idle cluster metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualIdleClusterMetric, value: float) -> float: ...


@dataclass
class SourceManualIdleClusterMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: ManualIdleClusterMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedManualIdleClusterMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualIdleClusterMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumManualIdleClusterMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualIdleClusterMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ManualIdleClusterMetricBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: ManualIdleClusterMetric, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class PercentManualIdleClusterMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualIdleClusterMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingManualIdleClusterMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualIdleClusterMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualIdleClusterMetricEngine:
    """Runs the manual idle cluster metric steps in order and keeps a trace of each."""

    steps: list[ManualIdleClusterMetricFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualIdleClusterMetric) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[ManualIdleClusterMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_idle_cluster_metric_engine(flags: Registry) -> ManualIdleClusterMetricEngine:
    return ManualIdleClusterMetricEngine(
        steps=[SourceManualIdleClusterMetricAdjuster(factors={"west": 0.85}), FlaggedManualIdleClusterMetricAdjuster(flags=flags, flag="manual-idle-cluster-metric-lenient", percent=-6.6), MinimumManualIdleClusterMetricAdjuster(minimum=49.3), ManualIdleClusterMetricBatchSizeOffsetAdjuster(weight=1.52), PercentManualIdleClusterMetricAdjuster(percent=-12.1), RoundingManualIdleClusterMetricAdjuster(step=5.0)],
        trace=[],
        floor=3.5,
        ceiling=37933.2,
    )


@dataclass
class ManualIdleClusterMetricView:
    """How screens and exports show a manual idle cluster metric."""

    code: str
    name_text: str
    job_id_text: str
    accuracy_text: str
    limit: str
    batch_size: str
    source: str
    ratio: str
    checksum: str
    status_label: str


def to_manual_idle_cluster_metric_view(item: ManualIdleClusterMetric) -> ManualIdleClusterMetricView:
    return ManualIdleClusterMetricView(
        code=item.code,
        name_text=item.name,
        job_id_text=truncate(item.job_id, 80),
        accuracy_text=format(item.accuracy, ".2f"),
        limit=str(item.limit),
        batch_size=str(item.batch_size),
        source=item.source,
        ratio=format(item.ratio, ".2f"),
        checksum=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_manual_idle_cluster_metric_views(items: list[ManualIdleClusterMetric]) -> list[ManualIdleClusterMetricView]:
    views: list[ManualIdleClusterMetricView] = []
    for item in items:
        views.append(to_manual_idle_cluster_metric_view(item))
    return views


def sum_manual_idle_cluster_metric_view(view: ManualIdleClusterMetricView) -> float:
    parsed_accuracy = float(view.accuracy_text)
    parsed_limit = int(view.limit)
    parsed_batch_size = int(view.batch_size)
    return parsed_accuracy + float(parsed_limit) + float(parsed_batch_size)


@dataclass
class ManualIdleClusterMetricReport:
    """Totals of manual idle cluster metrics by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_manual_idle_cluster_metric_report(
    title: str,
    items: list[ManualIdleClusterMetric],
    clock: Clock,
) -> ManualIdleClusterMetricReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return ManualIdleClusterMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def manual_idle_cluster_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.54
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_manual_idle_cluster_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_manual_idle_cluster_metric(score: float) -> str:
    """Names the band a manual idle cluster metric score falls in."""
    if score < 39.5:
        return "elevated"
    if score < 60.3:
        return "watch"
    return "minimal"
