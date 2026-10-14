"""Manual cursor metrics: the record, its validation rules, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.checkpoint.mapping_checkpoint import mapping_checkpoint_weight
from acme_data.domains.ingestion.mapping.checkpoint.pending_mapping_window import PendingMappingWindow
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualCursorMetricStatus(StrEnum):
    """Where a manual cursor metric is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualCursorMetric:
    """A manual cursor metric as the cursor team keeps it."""

    code: str
    title: str
    maximum: float
    null_ratio: float
    visible: bool
    accuracy: float
    status: ManualCursorMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualCursorMetricStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualCursorMetricStatus) -> bool:
        match self.status:
            case ManualCursorMetricStatus.OPEN:
                match next_:
                    case ManualCursorMetricStatus.ARCHIVED:
                        return True
                return False
            case ManualCursorMetricStatus.IN_REVIEW:
                return next_ == ManualCursorMetricStatus.REOPENED or next_ == ManualCursorMetricStatus.ARCHIVED
            case ManualCursorMetricStatus.RESOLVED:
                match next_:
                    case ManualCursorMetricStatus.ARCHIVED:
                        return True
                return False
            case ManualCursorMetricStatus.REOPENED:
                return next_ == ManualCursorMetricStatus.ARCHIVED
        return False

    def move_to(self, next_: ManualCursorMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual cursor metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_load(self) -> float:
        return round(self.accuracy - self.maximum, 2)

    def copy(self) -> ManualCursorMetric:
        return ManualCursorMetric(
            code=self.code,
            title=self.title,
            maximum=self.maximum,
            null_ratio=self.null_ratio,
            visible=self.visible,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_cursor_metric(code: str, title: str) -> ManualCursorMetric:
    """Starts a manual cursor metric in status open."""
    return ManualCursorMetric(
        code=code,
        title=title,
        maximum=0.0,
        null_ratio=0.0,
        visible=False,
        accuracy=0.0,
        status=ManualCursorMetricStatus.OPEN,
    )


class ManualCursorMetricRule(Protocol):
    """A rule a manual cursor metric must pass. Check returns its problems, or none."""

    def check(self, item: ManualCursorMetric) -> list[str]: ...


@dataclass
class ManualCursorMetricTitleLengthRule:
    max_length: int

    def check(self, item: ManualCursorMetric) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualCursorMetricMaximumRangeRule:
    min: float
    max: float

    def check(self, item: ManualCursorMetric) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualCursorMetricVisibleGuardRule:
    limit: float

    def check(self, item: ManualCursorMetric) -> list[str]:
        if item.visible and item.maximum > self.limit:
            return [f"maximum {item.maximum} exceeds {self.limit} while visible"]
        return []


@dataclass
class ManualCursorMetricAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: ManualCursorMetric) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualCursorMetricCodePrefixRule:
    prefix: str

    def check(self, item: ManualCursorMetric) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualCursorMetricValidator:
    """Runs every rule of a manual cursor metric."""

    rules: list[ManualCursorMetricRule]

    def validate(self, item: ManualCursorMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualCursorMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualCursorMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_cursor_metric_validator() -> ManualCursorMetricValidator:
    return ManualCursorMetricValidator(
        rules=[ManualCursorMetricTitleLengthRule(max_length=1000), ManualCursorMetricMaximumRangeRule(min=5.0, max=2161.8), ManualCursorMetricVisibleGuardRule(limit=6.3), ManualCursorMetricAccuracyRangeRule(min=8.1, max=2666.3), ManualCursorMetricCodePrefixRule(prefix="Q")],
    )


class ManualCursorMetricModifier(Protocol):
    """One step of the manual cursor metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualCursorMetric, value: float) -> float: ...


@dataclass
class CapManualCursorMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualCursorMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredManualCursorMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualCursorMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedManualCursorMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualCursorMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleManualCursorMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ManualCursorMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentManualCursorMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualCursorMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualCursorMetricEngine:
    """Runs the manual cursor metric steps in order and keeps a trace of each."""

    steps: list[ManualCursorMetricModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualCursorMetric) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualCursorMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_cursor_metric_engine(flags: Registry) -> ManualCursorMetricEngine:
    return ManualCursorMetricEngine(
        steps=[CapManualCursorMetricAdjuster(cap=2857.0), TieredManualCursorMetricAdjuster(bounds=[2020.0, 2207.0, 3569.0, 6390.0], rates=[1.05, 1.02, 0.82, 1.15]), FlaggedManualCursorMetricAdjuster(flags=flags, flag="manual-cursor-metric-pending", percent=-5.1), TitleManualCursorMetricAdjuster(factors={"south": 0.99, "retail": 1.28, "east": 0.76}), PercentManualCursorMetricAdjuster(percent=23.5)],
        trace=[],
        floor=0.3,
        ceiling=87461.8,
    )


@dataclass
class ManualCursorMetricView:
    """How screens and exports show a manual cursor metric."""

    code: str
    title: str
    maximum: str
    null_ratio: str
    visible_text: str
    accuracy: str
    status_label: str


def to_manual_cursor_metric_view(item: ManualCursorMetric) -> ManualCursorMetricView:
    return ManualCursorMetricView(
        code=truncate(item.code, 120),
        title=item.title,
        maximum=format(item.maximum, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        visible_text=f"{item.visible}",
        accuracy=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_manual_cursor_metric_views(items: list[ManualCursorMetric]) -> list[ManualCursorMetricView]:
    views: list[ManualCursorMetricView] = []
    for item in items:
        views.append(to_manual_cursor_metric_view(item))
    return views


def sum_manual_cursor_metric_view(view: ManualCursorMetricView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_null_ratio = float(view.null_ratio)
    parsed_accuracy = float(view.accuracy)
    return parsed_maximum + parsed_null_ratio + parsed_accuracy


@dataclass
class ManualCursorMetricReport:
    """Totals of manual cursor metrics by title."""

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


def build_manual_cursor_metric_report(
    title: str,
    items: list[ManualCursorMetric],
    clock: Clock,
) -> ManualCursorMetricReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return ManualCursorMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_manual_cursor_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_cursor_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 23055.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 23055.0:
            break
        spent += amount
        accepted += 1
    return accepted


def manual_cursor_metric_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def manual_cursor_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def summarize_pending_mapping_windows_for_metric(items: list[PendingMappingWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_manual_cursor_metrics_from_window(items: list[PendingMappingWindow]) -> list[ManualCursorMetric]:
    out: list[ManualCursorMetric] = []
    for item in items:
        derived = new_manual_cursor_metric(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def merge_manual_cursor_metric(item: ManualCursorMetric) -> float:
    return mapping_checkpoint_weight(2, True)
