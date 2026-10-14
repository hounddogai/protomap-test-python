"""Primary dimension thresholds: the record, its calculation, views, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.plan_forecast.batched_query_plan_template import (
    batched_query_plan_template_bucket,
)
from acme_data.domains.semantic.query_plan.plan_forecast.weighted_query_plan_metric import WeightedQueryPlanMetric
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class PrimaryDimensionThresholdStatus(StrEnum):
    """Where a primary dimension threshold is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PrimaryDimensionThreshold:
    """A primary dimension threshold. Its code is unique within a tenant."""

    code: str
    title: str
    discount: float
    feature_name: str
    bytes_scanned: int
    updated_at: int
    cost: float
    segment: str
    status: PrimaryDimensionThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryDimensionThresholdStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PrimaryDimensionThresholdStatus) -> bool:
        match self.status:
            case PrimaryDimensionThresholdStatus.IDLE:
                match next_:
                    case PrimaryDimensionThresholdStatus.DRAINING:
                        return True
                return False
            case PrimaryDimensionThresholdStatus.WARMING:
                return next_ == PrimaryDimensionThresholdStatus.READY or next_ == PrimaryDimensionThresholdStatus.STOPPED
            case PrimaryDimensionThresholdStatus.READY:
                return next_ == PrimaryDimensionThresholdStatus.DRAINING or next_ == PrimaryDimensionThresholdStatus.STOPPED
            case PrimaryDimensionThresholdStatus.DRAINING:
                match next_:
                    case PrimaryDimensionThresholdStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryDimensionThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary dimension threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_exposure(self) -> float:
        return round(float(self.updated_at) + float(self.bytes_scanned), 2)

    def copy(self) -> PrimaryDimensionThreshold:
        return PrimaryDimensionThreshold(
            code=self.code,
            title=self.title,
            discount=self.discount,
            feature_name=self.feature_name,
            bytes_scanned=self.bytes_scanned,
            updated_at=self.updated_at,
            cost=self.cost,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_primary_dimension_threshold(code: str, title: str) -> PrimaryDimensionThreshold:
    """Starts a primary dimension threshold in status idle."""
    return PrimaryDimensionThreshold(
        code=code,
        title=title,
        discount=0.0,
        feature_name="",
        bytes_scanned=0,
        updated_at=0,
        cost=0.0,
        segment="",
        status=PrimaryDimensionThresholdStatus.IDLE,
    )


class PrimaryDimensionThresholdFactor(Protocol):
    """One step of the primary dimension threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryDimensionThreshold, value: float) -> float: ...


@dataclass
class SegmentPrimaryDimensionThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: PrimaryDimensionThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimaryDimensionThresholdCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: PrimaryDimensionThreshold, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class FlaggedPrimaryDimensionThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryDimensionThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPrimaryDimensionThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryDimensionThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PrimaryDimensionThresholdEngine:
    """Runs the primary dimension threshold steps in order and keeps a trace of each."""

    steps: list[PrimaryDimensionThresholdFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryDimensionThreshold) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[PrimaryDimensionThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_dimension_threshold_engine(flags: Registry) -> PrimaryDimensionThresholdEngine:
    return PrimaryDimensionThresholdEngine(
        steps=[SegmentPrimaryDimensionThresholdAdjuster(factors={"north": 1.22, "central": 0.75}), PrimaryDimensionThresholdCostOffsetAdjuster(weight=1.87), FlaggedPrimaryDimensionThresholdAdjuster(flags=flags, flag="primary-dimension-threshold-pending", percent=-0.5), MinimumPrimaryDimensionThresholdAdjuster(minimum=4.3)],
        trace=[],
        floor=4.6,
        ceiling=48123.8,
    )


@dataclass
class PrimaryDimensionThresholdView:
    """How screens and exports show a primary dimension threshold."""

    code_text: str
    title: str
    discount: str
    feature_name: str
    bytes_scanned: str
    updated_at: str
    cost: str
    segment: str
    status_label: str


def to_primary_dimension_threshold_view(item: PrimaryDimensionThreshold) -> PrimaryDimensionThresholdView:
    return PrimaryDimensionThresholdView(
        code_text=item.code,
        title=item.title,
        discount=format(item.discount, ".2f"),
        feature_name=truncate(item.feature_name, 120),
        bytes_scanned=str(item.bytes_scanned),
        updated_at=str(item.updated_at),
        cost=format(item.cost, ".2f"),
        segment=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_primary_dimension_threshold_views(
    items: list[PrimaryDimensionThreshold],
) -> list[PrimaryDimensionThresholdView]:
    views: list[PrimaryDimensionThresholdView] = []
    for item in items:
        views.append(to_primary_dimension_threshold_view(item))
    return views


def sum_primary_dimension_threshold_view(view: PrimaryDimensionThresholdView) -> float:
    parsed_discount = float(view.discount)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_updated_at = int(view.updated_at)
    return parsed_discount + float(parsed_bytes_scanned) + float(parsed_updated_at)


def primary_dimension_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.81
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def primary_dimension_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def primary_dimension_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 96549.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 96549.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_weighted_query_plan_metrics_for_threshold(items: list[WeightedQueryPlanMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_primary_dimension_thresholds_from_metric(
    items: list[WeightedQueryPlanMetric],
) -> list[PrimaryDimensionThreshold]:
    out: list[PrimaryDimensionThreshold] = []
    for item in items:
        derived = new_primary_dimension_threshold(item.code + "-copy", item.label())
        out.append(derived)
    return out


def normalize_primary_dimension_threshold(item: PrimaryDimensionThreshold) -> str:
    return batched_query_plan_template_bucket(item.adjusted_exposure())
