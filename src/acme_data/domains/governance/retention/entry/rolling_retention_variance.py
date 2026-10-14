"""Rolling retention variances: the record, its calculation, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.snapshot.masking_rule_forecast import MaskingRuleForecast
from acme_data.domains.governance.masking_rule.snapshot.masking_rule_snapshot import masking_rule_snapshot_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingRetentionVarianceStatus(StrEnum):
    """Where a rolling retention variance is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollingRetentionVariance:
    """A rolling retention variance. Its code is unique within a tenant."""

    code: str
    label: str
    owner_id: str
    region: str
    accuracy: float
    ratio: float
    priority: int
    reviewer: str
    active: bool
    status: RollingRetentionVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingRetentionVarianceStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollingRetentionVarianceStatus) -> bool:
        match self.status:
            case RollingRetentionVarianceStatus.PROPOSED:
                match next_:
                    case RollingRetentionVarianceStatus.APPROVED | RollingRetentionVarianceStatus.WITHDRAWN:
                        return True
                return False
            case RollingRetentionVarianceStatus.APPROVED:
                return next_ == RollingRetentionVarianceStatus.WITHDRAWN
            case RollingRetentionVarianceStatus.REJECTED:
                match next_:
                    case RollingRetentionVarianceStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RollingRetentionVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling retention variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_value(self) -> float:
        return round(float(self.priority) * self.accuracy, 2)

    def copy(self) -> RollingRetentionVariance:
        return RollingRetentionVariance(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            region=self.region,
            accuracy=self.accuracy,
            ratio=self.ratio,
            priority=self.priority,
            reviewer=self.reviewer,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_rolling_retention_variance(code: str, label: str) -> RollingRetentionVariance:
    """Starts a rolling retention variance in status proposed."""
    return RollingRetentionVariance(
        code=code,
        label=label,
        owner_id="",
        region="",
        accuracy=0.0,
        ratio=0.0,
        priority=0,
        reviewer="",
        active=False,
        status=RollingRetentionVarianceStatus.PROPOSED,
    )


class RollingRetentionVarianceFactor(Protocol):
    """One step of the rolling retention variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingRetentionVariance, value: float) -> float: ...


@dataclass
class FlaggedRollingRetentionVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingRetentionVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRollingRetentionVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingRetentionVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapRollingRetentionVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingRetentionVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RollingRetentionVarianceEngine:
    """Runs the rolling retention variance steps in order and keeps a trace of each."""

    steps: list[RollingRetentionVarianceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollingRetentionVariance) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[RollingRetentionVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rolling_retention_variance_engine(flags: Registry) -> RollingRetentionVarianceEngine:
    return RollingRetentionVarianceEngine(
        steps=[FlaggedRollingRetentionVarianceAdjuster(flags=flags, flag="rolling-retention-variance-regional", percent=0.0), RoundingRollingRetentionVarianceAdjuster(step=0.1), CapRollingRetentionVarianceAdjuster(cap=22610.0)],
        trace=[],
        floor=4.7,
        ceiling=61363.6,
    )


@dataclass
class RollingRetentionVarianceView:
    """How screens and exports show a rolling retention variance."""

    code: str
    label: str
    owner_id: str
    region_text: str
    accuracy: str
    ratio: str
    priority: str
    reviewer_text: str
    active_text: str
    status_label: str


def to_rolling_retention_variance_view(item: RollingRetentionVariance) -> RollingRetentionVarianceView:
    return RollingRetentionVarianceView(
        code=item.code,
        label=item.label,
        owner_id=item.owner_id,
        region_text=item.region,
        accuracy=format(item.accuracy, ".2f"),
        ratio=format(item.ratio, ".2f"),
        priority=str(item.priority),
        reviewer_text=truncate(item.reviewer, 64),
        active_text=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_rolling_retention_variance_views(
    items: list[RollingRetentionVariance],
) -> list[RollingRetentionVarianceView]:
    views: list[RollingRetentionVarianceView] = []
    for item in items:
        views.append(to_rolling_retention_variance_view(item))
    return views


def sum_rolling_retention_variance_view(view: RollingRetentionVarianceView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_ratio = float(view.ratio)
    parsed_priority = int(view.priority)
    return parsed_accuracy + parsed_ratio + float(parsed_priority)


@dataclass
class RollingRetentionVarianceReport:
    """Totals of rolling retention variances by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_rolling_retention_variance_report(
    title: str,
    items: list[RollingRetentionVariance],
    clock: Clock,
) -> RollingRetentionVarianceReport:
    groups: dict[str, list[RollingRetentionVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingRetentionVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return RollingRetentionVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_rolling_retention_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-retention-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def rolling_retention_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def merge_rolling_retention_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rolling_retention_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.88
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_masking_rule_forecasts_for_variance(items: list[MaskingRuleForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_rolling_retention_variances_from_forecast(
    items: list[MaskingRuleForecast],
) -> list[RollingRetentionVariance]:
    out: list[RollingRetentionVariance] = []
    for item in items:
        derived = new_rolling_retention_variance(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def split_rolling_retention_variance(item: RollingRetentionVariance) -> str:
    return masking_rule_snapshot_bucket(item.adjusted_value())
