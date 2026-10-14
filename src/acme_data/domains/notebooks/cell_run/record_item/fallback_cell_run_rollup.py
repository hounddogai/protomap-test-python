"""Fallback cell run rollups: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.export_schedule.adaptive_export_mapping import (
    adaptive_export_mapping_weight,
)
from acme_data.domains.notebooks.export_item.export_schedule.primary_export_schedule import PrimaryExportSchedule
from acme_data.domains.notebooks.snapshot.snapshot_review.regional_snapshot_review import (
    regional_snapshot_review_bucket,
)
from acme_data.domains.notebooks.snapshot.snapshot_review.rolling_snapshot_notice import RollingSnapshotNotice
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class FallbackCellRunRollupStatus(StrEnum):
    """Where a fallback cell run rollup is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class FallbackCellRunRollup:
    """A fallback cell run rollup. Its code is unique within a tenant."""

    code: str
    title: str
    row_count: int
    phone: str
    retries: int
    margin: float
    segment: str
    active: bool
    maximum: float
    discount: float
    bytes_scanned: int
    status: FallbackCellRunRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackCellRunRollupStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: FallbackCellRunRollupStatus) -> bool:
        match self.status:
            case FallbackCellRunRollupStatus.PROPOSED:
                return next_ == FallbackCellRunRollupStatus.REJECTED
            case FallbackCellRunRollupStatus.APPROVED:
                match next_:
                    case FallbackCellRunRollupStatus.REJECTED:
                        return True
                return False
            case FallbackCellRunRollupStatus.REJECTED:
                return next_ == FallbackCellRunRollupStatus.WITHDRAWN
        return False

    def move_to(self, next_: FallbackCellRunRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback cell run rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_total(self) -> float:
        return round(self.discount - float(self.row_count), 2)

    def copy(self) -> FallbackCellRunRollup:
        return FallbackCellRunRollup(
            code=self.code,
            title=self.title,
            row_count=self.row_count,
            phone=self.phone,
            retries=self.retries,
            margin=self.margin,
            segment=self.segment,
            active=self.active,
            maximum=self.maximum,
            discount=self.discount,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_fallback_cell_run_rollup(code: str, title: str) -> FallbackCellRunRollup:
    """Starts a fallback cell run rollup in status proposed."""
    return FallbackCellRunRollup(
        code=code,
        title=title,
        row_count=0,
        phone="",
        retries=0,
        margin=0.0,
        segment="",
        active=False,
        maximum=0.0,
        discount=0.0,
        bytes_scanned=0,
        status=FallbackCellRunRollupStatus.PROPOSED,
    )


class FallbackCellRunRollupRule(Protocol):
    """A rule a fallback cell run rollup must pass. Check returns its problems, or none."""

    def check(self, item: FallbackCellRunRollup) -> list[str]: ...


@dataclass
class FallbackCellRunRollupMaximumRangeRule:
    min: float
    max: float

    def check(self, item: FallbackCellRunRollup) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class FallbackCellRunRollupRequiredCodeRule:
    message: str

    def check(self, item: FallbackCellRunRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackCellRunRollupMarginRangeRule:
    min: float
    max: float

    def check(self, item: FallbackCellRunRollup) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackCellRunRollupRequiredPhoneRule:
    message: str

    def check(self, item: FallbackCellRunRollup) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackCellRunRollupRowCountRangeRule:
    min: int
    max: int

    def check(self, item: FallbackCellRunRollup) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackCellRunRollupAllowedSegmentRule:
    allowed: list[str]

    def check(self, item: FallbackCellRunRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.segment) in self.allowed:
            return [f"segment {item.segment} is too long"]
        return []


@dataclass
class FallbackCellRunRollupValidator:
    """Runs every rule of a fallback cell run rollup."""

    rules: list[FallbackCellRunRollupRule]

    def validate(self, item: FallbackCellRunRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackCellRunRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackCellRunRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_cell_run_rollup_validator() -> FallbackCellRunRollupValidator:
    return FallbackCellRunRollupValidator(
        rules=[FallbackCellRunRollupMaximumRangeRule(min=9.3, max=2750.6), FallbackCellRunRollupRequiredCodeRule(message="fallback cell run rollup needs a value"), FallbackCellRunRollupMarginRangeRule(min=6.6, max=903.7), FallbackCellRunRollupRequiredPhoneRule(message="fallback cell run rollup needs this field"), FallbackCellRunRollupRowCountRangeRule(min=32, max=255), FallbackCellRunRollupAllowedSegmentRule(allowed=["capped", "strict", "legacy"])],
    )


class FallbackCellRunRollupFactor(Protocol):
    """One step of the fallback cell run rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackCellRunRollup, value: float) -> float: ...


@dataclass
class TieredFallbackCellRunRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackCellRunRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapFallbackCellRunRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackCellRunRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedFallbackCellRunRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackCellRunRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SegmentFallbackCellRunRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: FallbackCellRunRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FallbackCellRunRollupEngine:
    """Runs the fallback cell run rollup steps in order and keeps a trace of each."""

    steps: list[FallbackCellRunRollupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FallbackCellRunRollup) -> float:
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

    def evaluate_all(self, items: list[FallbackCellRunRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_fallback_cell_run_rollup_engine(flags: Registry) -> FallbackCellRunRollupEngine:
    return FallbackCellRunRollupEngine(
        steps=[TieredFallbackCellRunRollupAdjuster(bounds=[1919.0, 6748.0, 8943.0], rates=[0.91, 0.92, 1.11]), CapFallbackCellRunRollupAdjuster(cap=12200.0), FlaggedFallbackCellRunRollupAdjuster(flags=flags, flag="fallback-cell-run-rollup-tiered", percent=-8.9), SegmentFallbackCellRunRollupAdjuster(factors={"retail": 1.05, "north": 1.33})],
        trace=[],
        floor=2.2,
        ceiling=11478.0,
    )


@dataclass
class FallbackCellRunRollupView:
    """How screens and exports show a fallback cell run rollup."""

    code: str
    title: str
    row_count: str
    phone: str
    retries_text: str
    margin: str
    segment: str
    active: str
    maximum: str
    discount: str
    bytes_scanned_text: str
    status_label: str


def to_fallback_cell_run_rollup_view(item: FallbackCellRunRollup) -> FallbackCellRunRollupView:
    return FallbackCellRunRollupView(
        code=item.code,
        title=truncate(item.title, 120),
        row_count=str(item.row_count),
        phone=truncate(item.phone, 40),
        retries_text=str(item.retries),
        margin=format(item.margin, ".2f"),
        segment=truncate(item.segment, 64),
        active=f"{item.active}",
        maximum=format(item.maximum, ".2f"),
        discount=format(item.discount, ".2f"),
        bytes_scanned_text=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_cell_run_rollup_views(items: list[FallbackCellRunRollup]) -> list[FallbackCellRunRollupView]:
    views: list[FallbackCellRunRollupView] = []
    for item in items:
        views.append(to_fallback_cell_run_rollup_view(item))
    return views


def sum_fallback_cell_run_rollup_view(view: FallbackCellRunRollupView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_retries = int(view.retries_text)
    parsed_margin = float(view.margin)
    return float(parsed_row_count) + float(parsed_retries) + parsed_margin


def fallback_cell_run_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def fallback_cell_run_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.8
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_primary_export_schedules_for_rollup(items: list[PrimaryExportSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_fallback_cell_run_rollups_from_schedule(
    items: list[PrimaryExportSchedule],
) -> list[FallbackCellRunRollup]:
    out: list[FallbackCellRunRollup] = []
    for item in items:
        derived = new_fallback_cell_run_rollup(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def resolve_fallback_cell_run_rollup(item: FallbackCellRunRollup) -> float:
    return adaptive_export_mapping_weight(2, True)


def summarize_rolling_snapshot_notices_for_rollup(items: list[RollingSnapshotNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_fallback_cell_run_rollups_from_notice(items: list[RollingSnapshotNotice]) -> list[FallbackCellRunRollup]:
    out: list[FallbackCellRunRollup] = []
    for item in items:
        derived = new_fallback_cell_run_rollup(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def reconcile_fallback_cell_run_rollup(item: FallbackCellRunRollup) -> str:
    return regional_snapshot_review_bucket(item.effective_total())
