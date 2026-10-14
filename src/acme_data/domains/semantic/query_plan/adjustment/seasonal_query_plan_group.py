"""Seasonal query plan groups: the record, its calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class SeasonalQueryPlanGroupStatus(StrEnum):
    """Where a seasonal query plan group is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SeasonalQueryPlanGroup:
    """The record of a seasonal query plan group and its current status."""

    code: str
    name: str
    amount: float
    dataset_id: str
    starts_at: int
    channel: str
    approved: bool
    watermark: int
    weight: float
    status: SeasonalQueryPlanGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalQueryPlanGroupStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalQueryPlanGroupStatus) -> bool:
        match self.status:
            case SeasonalQueryPlanGroupStatus.CREATED:
                match next_:
                    case SeasonalQueryPlanGroupStatus.PUBLISHED | SeasonalQueryPlanGroupStatus.RETIRED:
                        return True
                return False
            case SeasonalQueryPlanGroupStatus.VALIDATED:
                match next_:
                    case SeasonalQueryPlanGroupStatus.RETIRED:
                        return True
                return False
            case SeasonalQueryPlanGroupStatus.PUBLISHED:
                return next_ == SeasonalQueryPlanGroupStatus.RETIRED
        return False

    def move_to(self, next_: SeasonalQueryPlanGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal query plan group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_total(self) -> float:
        return round(self.weight + float(self.starts_at), 2)

    def copy(self) -> SeasonalQueryPlanGroup:
        return SeasonalQueryPlanGroup(
            code=self.code,
            name=self.name,
            amount=self.amount,
            dataset_id=self.dataset_id,
            starts_at=self.starts_at,
            channel=self.channel,
            approved=self.approved,
            watermark=self.watermark,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_seasonal_query_plan_group(code: str, name: str) -> SeasonalQueryPlanGroup:
    """Starts a seasonal query plan group in status created."""
    return SeasonalQueryPlanGroup(
        code=code,
        name=name,
        amount=0.0,
        dataset_id="",
        starts_at=0,
        channel="",
        approved=False,
        watermark=0,
        weight=0.0,
        status=SeasonalQueryPlanGroupStatus.CREATED,
    )


class SeasonalQueryPlanGroupModifier(Protocol):
    """One step of the seasonal query plan group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalQueryPlanGroup, value: float) -> float: ...


@dataclass
class MinimumSeasonalQueryPlanGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalQueryPlanGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredSeasonalQueryPlanGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalQueryPlanGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingSeasonalQueryPlanGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalQueryPlanGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ChannelSeasonalQueryPlanGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: SeasonalQueryPlanGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapSeasonalQueryPlanGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalQueryPlanGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentSeasonalQueryPlanGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalQueryPlanGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalQueryPlanGroupEngine:
    """Runs the seasonal query plan group steps in order and keeps a trace of each."""

    steps: list[SeasonalQueryPlanGroupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalQueryPlanGroup) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[SeasonalQueryPlanGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_query_plan_group_engine() -> SeasonalQueryPlanGroupEngine:
    return SeasonalQueryPlanGroupEngine(
        steps=[MinimumSeasonalQueryPlanGroupAdjuster(minimum=47.4), TieredSeasonalQueryPlanGroupAdjuster(bounds=[6082.0, 8558.0], rates=[0.98, 0.83]), RoundingSeasonalQueryPlanGroupAdjuster(step=0.1), ChannelSeasonalQueryPlanGroupAdjuster(factors={"north": 1.23, "central": 0.92}), CapSeasonalQueryPlanGroupAdjuster(cap=29911.0), PercentSeasonalQueryPlanGroupAdjuster(percent=-22.6)],
        trace=[],
        floor=4.7,
        ceiling=81877.4,
    )


@dataclass
class SeasonalQueryPlanGroupView:
    """How screens and exports show a seasonal query plan group."""

    code_text: str
    name: str
    amount: str
    dataset_id: str
    starts_at: str
    channel_text: str
    approved_text: str
    watermark: str
    weight: str
    status_label: str


def to_seasonal_query_plan_group_view(item: SeasonalQueryPlanGroup) -> SeasonalQueryPlanGroupView:
    return SeasonalQueryPlanGroupView(
        code_text=truncate(item.code, 80),
        name=item.name,
        amount=format(item.amount, ".2f"),
        dataset_id=truncate(item.dataset_id, 40),
        starts_at=str(item.starts_at),
        channel_text=item.channel,
        approved_text=f"{item.approved}",
        watermark=str(item.watermark),
        weight=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_query_plan_group_views(items: list[SeasonalQueryPlanGroup]) -> list[SeasonalQueryPlanGroupView]:
    views: list[SeasonalQueryPlanGroupView] = []
    for item in items:
        views.append(to_seasonal_query_plan_group_view(item))
    return views


def sum_seasonal_query_plan_group_view(view: SeasonalQueryPlanGroupView) -> float:
    parsed_amount = float(view.amount)
    parsed_starts_at = int(view.starts_at)
    parsed_watermark = int(view.watermark)
    return parsed_amount + float(parsed_starts_at) + float(parsed_watermark)


def normalize_seasonal_query_plan_group_code(code: str) -> str:
    """Puts a seasonal query plan group code in its canonical SQPG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SQPG-"):
        return clean
    return f"SQPG-{clean.replace(' ', '-')}"


def seasonal_query_plan_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.01
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
