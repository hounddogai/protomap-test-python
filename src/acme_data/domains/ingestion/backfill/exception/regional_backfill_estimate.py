"""Regional backfill estimates: the record, its validation rules, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.adjustment.strict_mapping_adjustment import StrictMappingAdjustment
from acme_data.domains.ingestion.mapping.adjustment.tiered_mapping_exception import tiered_mapping_exception_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalBackfillEstimateStatus(StrEnum):
    """Where a regional backfill estimate is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RegionalBackfillEstimate:
    """The record of a regional backfill estimate and its current status."""

    code: str
    label: str
    weight: float
    model_id: str
    drift: float
    freshness_hours: int
    segment: str
    watermark: int
    status: RegionalBackfillEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalBackfillEstimateStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RegionalBackfillEstimateStatus) -> bool:
        match self.status:
            case RegionalBackfillEstimateStatus.PROPOSED:
                return next_ == RegionalBackfillEstimateStatus.APPROVED or next_ == RegionalBackfillEstimateStatus.REJECTED
            case RegionalBackfillEstimateStatus.APPROVED:
                return next_ == RegionalBackfillEstimateStatus.REJECTED or next_ == RegionalBackfillEstimateStatus.WITHDRAWN
            case RegionalBackfillEstimateStatus.REJECTED:
                return next_ == RegionalBackfillEstimateStatus.WITHDRAWN
        return False

    def move_to(self, next_: RegionalBackfillEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional backfill estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_load(self) -> float:
        return round(float(self.watermark) * float(self.freshness_hours), 2)

    def copy(self) -> RegionalBackfillEstimate:
        return RegionalBackfillEstimate(
            code=self.code,
            label=self.label,
            weight=self.weight,
            model_id=self.model_id,
            drift=self.drift,
            freshness_hours=self.freshness_hours,
            segment=self.segment,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_regional_backfill_estimate(code: str, label: str) -> RegionalBackfillEstimate:
    """Starts a regional backfill estimate in status proposed."""
    return RegionalBackfillEstimate(
        code=code,
        label=label,
        weight=0.0,
        model_id="",
        drift=0.0,
        freshness_hours=0,
        segment="",
        watermark=0,
        status=RegionalBackfillEstimateStatus.PROPOSED,
    )


class RegionalBackfillEstimateRule(Protocol):
    """A rule a regional backfill estimate must pass. Check returns its problems, or none."""

    def check(self, item: RegionalBackfillEstimate) -> list[str]: ...


@dataclass
class RegionalBackfillEstimateAllowedSegmentRule:
    allowed: list[str]

    def check(self, item: RegionalBackfillEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.segment) in self.allowed:
            return [f"segment {item.segment} is not allowed"]
        return []


@dataclass
class RegionalBackfillEstimateLabelLengthRule:
    max_length: int

    def check(self, item: RegionalBackfillEstimate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalBackfillEstimateFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: RegionalBackfillEstimate) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalBackfillEstimateCodeLengthRule:
    max_length: int

    def check(self, item: RegionalBackfillEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalBackfillEstimateValidator:
    """Runs every rule of a regional backfill estimate."""

    rules: list[RegionalBackfillEstimateRule]

    def validate(self, item: RegionalBackfillEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalBackfillEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalBackfillEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_backfill_estimate_validator() -> RegionalBackfillEstimateValidator:
    return RegionalBackfillEstimateValidator(
        rules=[RegionalBackfillEstimateAllowedSegmentRule(allowed=["strict", "lenient"]), RegionalBackfillEstimateLabelLengthRule(max_length=120), RegionalBackfillEstimateFreshnessHoursRangeRule(min=16, max=80), RegionalBackfillEstimateCodeLengthRule(max_length=32)],
    )


@dataclass
class RegionalBackfillEstimateView:
    """How screens and exports show a regional backfill estimate."""

    code: str
    label: str
    weight: str
    model_id: str
    drift: str
    freshness_hours_text: str
    segment: str
    watermark: str
    status_label: str


def to_regional_backfill_estimate_view(item: RegionalBackfillEstimate) -> RegionalBackfillEstimateView:
    return RegionalBackfillEstimateView(
        code=item.code,
        label=truncate(item.label, 64),
        weight=format(item.weight, ".2f"),
        model_id=item.model_id,
        drift=format(item.drift, ".2f"),
        freshness_hours_text=str(item.freshness_hours),
        segment=item.segment,
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_regional_backfill_estimate_views(
    items: list[RegionalBackfillEstimate],
) -> list[RegionalBackfillEstimateView]:
    views: list[RegionalBackfillEstimateView] = []
    for item in items:
        views.append(to_regional_backfill_estimate_view(item))
    return views


def sum_regional_backfill_estimate_view(view: RegionalBackfillEstimateView) -> float:
    parsed_weight = float(view.weight)
    parsed_drift = float(view.drift)
    parsed_freshness_hours = int(view.freshness_hours_text)
    return parsed_weight + parsed_drift + float(parsed_freshness_hours)


@dataclass
class RegionalBackfillEstimateReport:
    """Totals of regional backfill estimates by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_regional_backfill_estimate_report(
    title: str,
    items: list[RegionalBackfillEstimate],
    clock: Clock,
) -> RegionalBackfillEstimateReport:
    groups: dict[str, list[RegionalBackfillEstimate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalBackfillEstimate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return RegionalBackfillEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_regional_backfill_estimate_code(code: str) -> str:
    """Puts a regional backfill estimate code in its canonical RBE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RBE-"):
        return clean
    return f"RBE-{clean.replace(' ', '-')}"


def regional_backfill_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.73
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_regional_backfill_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-backfill-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_regional_backfill_estimate(score: float) -> str:
    """Names the band a regional backfill estimate score falls in."""
    if score < 5.6:
        return "medium"
    if score < 45.7:
        return "minimal"
    return "ok"


def summarize_strict_mapping_adjustments_for_estimate(items: list[StrictMappingAdjustment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_regional_backfill_estimates_from_adjustment(
    items: list[StrictMappingAdjustment],
) -> list[RegionalBackfillEstimate]:
    out: list[RegionalBackfillEstimate] = []
    for item in items:
        derived = new_regional_backfill_estimate(item.code + "-next", item.label())
        out.append(derived)
    return out


def project_regional_backfill_estimate(item: RegionalBackfillEstimate) -> str:
    return tiered_mapping_exception_bucket(item.projected_load())
