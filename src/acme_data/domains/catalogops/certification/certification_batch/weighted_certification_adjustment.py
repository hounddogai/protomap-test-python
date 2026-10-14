"""Weighted certification adjustments: the record, its calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.item.scheduled_tag_policy_snapshot import (
    ScheduledTagPolicySnapshot,
    classify_scheduled_tag_policy_snapshot,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedCertificationAdjustmentStatus(StrEnum):
    """Where a weighted certification adjustment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WeightedCertificationAdjustment:
    """A weighted certification adjustment. Its code is unique within a tenant."""

    code: str
    title: str
    duration_minutes: int
    cost: float
    maximum: float
    minimum: float
    description: str
    pinned: bool
    drift: float
    rate: float
    ceiling: float
    status: WeightedCertificationAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedCertificationAdjustmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WeightedCertificationAdjustmentStatus) -> bool:
        match self.status:
            case WeightedCertificationAdjustmentStatus.DRAFT:
                return next_ == WeightedCertificationAdjustmentStatus.ACTIVE
            case WeightedCertificationAdjustmentStatus.PENDING:
                match next_:
                    case WeightedCertificationAdjustmentStatus.CLOSED:
                        return True
                return False
            case WeightedCertificationAdjustmentStatus.ACTIVE:
                return next_ == WeightedCertificationAdjustmentStatus.SUSPENDED or next_ == WeightedCertificationAdjustmentStatus.CLOSED
            case WeightedCertificationAdjustmentStatus.SUSPENDED:
                match next_:
                    case WeightedCertificationAdjustmentStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedCertificationAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted certification adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_exposure(self) -> float:
        return round(self.rate * self.maximum, 2)

    def copy(self) -> WeightedCertificationAdjustment:
        return WeightedCertificationAdjustment(
            code=self.code,
            title=self.title,
            duration_minutes=self.duration_minutes,
            cost=self.cost,
            maximum=self.maximum,
            minimum=self.minimum,
            description=self.description,
            pinned=self.pinned,
            drift=self.drift,
            rate=self.rate,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_certification_adjustment(code: str, title: str) -> WeightedCertificationAdjustment:
    """Starts a weighted certification adjustment in status draft."""
    return WeightedCertificationAdjustment(
        code=code,
        title=title,
        duration_minutes=0,
        cost=0.0,
        maximum=0.0,
        minimum=0.0,
        description="",
        pinned=False,
        drift=0.0,
        rate=0.0,
        ceiling=0.0,
        status=WeightedCertificationAdjustmentStatus.DRAFT,
    )


class WeightedCertificationAdjustmentAdjuster(Protocol):
    """One step of the weighted certification adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedCertificationAdjustment, value: float) -> float: ...


@dataclass
class WeightedCertificationAdjustmentRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: WeightedCertificationAdjustment, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class PercentWeightedCertificationAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedCertificationAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedWeightedCertificationAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedCertificationAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleWeightedCertificationAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: WeightedCertificationAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class WeightedCertificationAdjustmentEngine:
    """Runs the weighted certification adjustment steps in order and keeps a trace of each."""

    steps: list[WeightedCertificationAdjustmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedCertificationAdjustment) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedCertificationAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_certification_adjustment_engine(flags: Registry) -> WeightedCertificationAdjustmentEngine:
    return WeightedCertificationAdjustmentEngine(
        steps=[WeightedCertificationAdjustmentRateOffsetAdjuster(weight=1.38), PercentWeightedCertificationAdjustmentAdjuster(percent=4.4), FlaggedWeightedCertificationAdjustmentAdjuster(flags=flags, flag="weighted-certification-adjustment-global", percent=-5.3), TitleWeightedCertificationAdjustmentAdjuster(factors={"retail": 0.81, "west": 0.96, "east": 1.25})],
        trace=[],
        floor=3.9,
        ceiling=25235.0,
    )


@dataclass
class WeightedCertificationAdjustmentReport:
    """Totals of weighted certification adjustments by title."""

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


def build_weighted_certification_adjustment_report(
    title: str,
    items: list[WeightedCertificationAdjustment],
    clock: Clock,
) -> WeightedCertificationAdjustmentReport:
    groups: dict[str, list[WeightedCertificationAdjustment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedCertificationAdjustment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return WeightedCertificationAdjustmentReport(
        title=title,
        totals=totals,
        counts=counts,
        generated_at=clock.now(),
    )


def weighted_certification_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.54
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def weighted_certification_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def normalize_weighted_certification_adjustment_code(code: str) -> str:
    """Puts a weighted certification adjustment code in its canonical WCA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WCA-"):
        return clean
    return f"WCA-{clean.replace(' ', '-')}"


def summarize_scheduled_tag_policy_snapshots_for_adjustment(
    items: list[ScheduledTagPolicySnapshot],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_weighted_certification_adjustments_from_snapshot(
    items: list[ScheduledTagPolicySnapshot],
) -> list[WeightedCertificationAdjustment]:
    out: list[WeightedCertificationAdjustment] = []
    for item in items:
        derived = new_weighted_certification_adjustment(item.code + "-copy", item.label())
        out.append(derived)
    return out


def score_weighted_certification_adjustment(item: WeightedCertificationAdjustment) -> str:
    return classify_scheduled_tag_policy_snapshot(item.projected_exposure())
