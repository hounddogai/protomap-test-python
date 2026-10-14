"""Seasonal metric policies: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalMetricPolicyStatus(StrEnum):
    """Where a seasonal metric policy is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class SeasonalMetricPolicy:
    """The record of a seasonal metric policy and its current status."""

    code: str
    label: str
    dataset_id: str
    visible: bool
    bytes_scanned: int
    status: SeasonalMetricPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalMetricPolicyStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: SeasonalMetricPolicyStatus) -> bool:
        match self.status:
            case SeasonalMetricPolicyStatus.PLANNED:
                return next_ == SeasonalMetricPolicyStatus.IN_PROGRESS
            case SeasonalMetricPolicyStatus.SCHEDULED:
                match next_:
                    case SeasonalMetricPolicyStatus.IN_PROGRESS:
                        return True
                return False
            case SeasonalMetricPolicyStatus.IN_PROGRESS:
                match next_:
                    case SeasonalMetricPolicyStatus.COMPLETED | SeasonalMetricPolicyStatus.CANCELLED:
                        return True
                return False
            case SeasonalMetricPolicyStatus.COMPLETED:
                return next_ == SeasonalMetricPolicyStatus.CANCELLED
        return False

    def move_to(self, next_: SeasonalMetricPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal metric policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return float(self.bytes_scanned)

    def copy(self) -> SeasonalMetricPolicy:
        return SeasonalMetricPolicy(
            code=self.code,
            label=self.label,
            dataset_id=self.dataset_id,
            visible=self.visible,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_seasonal_metric_policy(code: str, label: str) -> SeasonalMetricPolicy:
    """Starts a seasonal metric policy in status planned."""
    return SeasonalMetricPolicy(
        code=code,
        label=label,
        dataset_id="",
        visible=False,
        bytes_scanned=0,
        status=SeasonalMetricPolicyStatus.PLANNED,
    )


class SeasonalMetricPolicyRule(Protocol):
    """A rule a seasonal metric policy must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalMetricPolicy) -> list[str]: ...


@dataclass
class SeasonalMetricPolicyCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalMetricPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalMetricPolicyRequiredDatasetIdRule:
    message: str

    def check(self, item: SeasonalMetricPolicy) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalMetricPolicyCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalMetricPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalMetricPolicyDatasetIdLengthRule:
    max_length: int

    def check(self, item: SeasonalMetricPolicy) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalMetricPolicyValidator:
    """Runs every rule of a seasonal metric policy."""

    rules: list[SeasonalMetricPolicyRule]

    def validate(self, item: SeasonalMetricPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalMetricPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalMetricPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_metric_policy_validator() -> SeasonalMetricPolicyValidator:
    return SeasonalMetricPolicyValidator(
        rules=[SeasonalMetricPolicyCodePrefixRule(prefix="Q"), SeasonalMetricPolicyRequiredDatasetIdRule(message="seasonal metric policy needs this field"), SeasonalMetricPolicyCodeLengthRule(max_length=32), SeasonalMetricPolicyDatasetIdLengthRule(max_length=32)],
    )


class SeasonalMetricPolicyAdjuster(Protocol):
    """One step of the seasonal metric policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalMetricPolicy, value: float) -> float: ...


@dataclass
class MinimumSeasonalMetricPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalMetricPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SeasonalMetricPolicyBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: SeasonalMetricPolicy, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class LabelSeasonalMetricPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: SeasonalMetricPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SeasonalMetricPolicyEngine:
    """Runs the seasonal metric policy steps in order and keeps a trace of each."""

    steps: list[SeasonalMetricPolicyAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SeasonalMetricPolicy) -> float:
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

    def evaluate_all(self, items: list[SeasonalMetricPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_seasonal_metric_policy_engine() -> SeasonalMetricPolicyEngine:
    return SeasonalMetricPolicyEngine(
        steps=[MinimumSeasonalMetricPolicyAdjuster(minimum=30.9), SeasonalMetricPolicyBytesScannedOffsetAdjuster(weight=0.29), LabelSeasonalMetricPolicyAdjuster(factors={"west": 0.77})],
        trace=[],
        floor=4.4,
        ceiling=70163.9,
    )


@dataclass
class SeasonalMetricPolicyView:
    """How screens and exports show a seasonal metric policy."""

    code: str
    label: str
    dataset_id_text: str
    visible_text: str
    bytes_scanned: str
    status_label: str


def to_seasonal_metric_policy_view(item: SeasonalMetricPolicy) -> SeasonalMetricPolicyView:
    return SeasonalMetricPolicyView(
        code=item.code,
        label=truncate(item.label, 64),
        dataset_id_text=truncate(item.dataset_id, 64),
        visible_text=f"{item.visible}",
        bytes_scanned=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_metric_policy_views(items: list[SeasonalMetricPolicy]) -> list[SeasonalMetricPolicyView]:
    views: list[SeasonalMetricPolicyView] = []
    for item in items:
        views.append(to_seasonal_metric_policy_view(item))
    return views


def sum_seasonal_metric_policy_view(view: SeasonalMetricPolicyView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_bytes_scanned)


@dataclass
class SeasonalMetricPolicyReport:
    """Totals of seasonal metric policies by label."""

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


def build_seasonal_metric_policy_report(
    title: str,
    items: list[SeasonalMetricPolicy],
    clock: Clock,
) -> SeasonalMetricPolicyReport:
    groups: dict[str, list[SeasonalMetricPolicy]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalMetricPolicy] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return SeasonalMetricPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_seasonal_metric_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-metric-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_seasonal_metric_policy_code(code: str) -> str:
    """Puts a seasonal metric policy code in its canonical SMP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SMP-"):
        return clean
    return f"SMP-{clean.replace(' ', '-')}"


def classify_seasonal_metric_policy(score: float) -> str:
    """Names the band a seasonal metric policy score falls in."""
    if score < 10.1:
        return "minimal"
    if score < 25.6:
        return "high"
    if score < 52.8:
        return "ok"
    if score < 63.1:
        return "watch"
    return "low"
