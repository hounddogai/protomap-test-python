"""Batched backfill variances: the record, its calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BatchedBackfillVarianceStatus(StrEnum):
    """Where a batched backfill variance is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BatchedBackfillVariance:
    """A batched backfill variance as the backfill team keeps it."""

    code: str
    name: str
    created_at: int
    window_days: int
    margin: float
    column: str
    retries: int
    row_count: int
    quantity: int
    expires_at: int
    status: BatchedBackfillVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedBackfillVarianceStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BatchedBackfillVarianceStatus) -> bool:
        match self.status:
            case BatchedBackfillVarianceStatus.PLANNED:
                return next_ == BatchedBackfillVarianceStatus.SCHEDULED or next_ == BatchedBackfillVarianceStatus.COMPLETED
            case BatchedBackfillVarianceStatus.SCHEDULED:
                return next_ == BatchedBackfillVarianceStatus.IN_PROGRESS
            case BatchedBackfillVarianceStatus.IN_PROGRESS:
                match next_:
                    case BatchedBackfillVarianceStatus.COMPLETED:
                        return True
                return False
            case BatchedBackfillVarianceStatus.COMPLETED:
                return next_ == BatchedBackfillVarianceStatus.CANCELLED
        return False

    def move_to(self, next_: BatchedBackfillVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched backfill variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_load(self) -> float:
        return round(self.margin - float(self.row_count), 2)

    def copy(self) -> BatchedBackfillVariance:
        return BatchedBackfillVariance(
            code=self.code,
            name=self.name,
            created_at=self.created_at,
            window_days=self.window_days,
            margin=self.margin,
            column=self.column,
            retries=self.retries,
            row_count=self.row_count,
            quantity=self.quantity,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_backfill_variance(code: str, name: str) -> BatchedBackfillVariance:
    """Starts a batched backfill variance in status planned."""
    return BatchedBackfillVariance(
        code=code,
        name=name,
        created_at=0,
        window_days=0,
        margin=0.0,
        column="",
        retries=0,
        row_count=0,
        quantity=0,
        expires_at=0,
        status=BatchedBackfillVarianceStatus.PLANNED,
    )


class BatchedBackfillVarianceModifier(Protocol):
    """One step of the batched backfill variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedBackfillVariance, value: float) -> float: ...


@dataclass
class BatchedBackfillVarianceMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: BatchedBackfillVariance, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class FlaggedBatchedBackfillVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedBackfillVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingBatchedBackfillVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedBackfillVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapBatchedBackfillVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedBackfillVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentBatchedBackfillVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedBackfillVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameBatchedBackfillVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: BatchedBackfillVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BatchedBackfillVarianceEngine:
    """Runs the batched backfill variance steps in order and keeps a trace of each."""

    steps: list[BatchedBackfillVarianceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedBackfillVariance) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedBackfillVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_backfill_variance_engine(flags: Registry) -> BatchedBackfillVarianceEngine:
    return BatchedBackfillVarianceEngine(
        steps=[BatchedBackfillVarianceMarginOffsetAdjuster(weight=0.17), FlaggedBatchedBackfillVarianceAdjuster(flags=flags, flag="batched-backfill-variance-adaptive", percent=10.0), RoundingBatchedBackfillVarianceAdjuster(step=0.25), CapBatchedBackfillVarianceAdjuster(cap=14893.0), PercentBatchedBackfillVarianceAdjuster(percent=1.6), NameBatchedBackfillVarianceAdjuster(factors={"east": 1.1, "central": 0.75, "retail": 1.22})],
        trace=[],
        floor=4.2,
        ceiling=29623.0,
    )


@dataclass
class BatchedBackfillVarianceView:
    """How screens and exports show a batched backfill variance."""

    code: str
    name: str
    created_at_text: str
    window_days: str
    margin: str
    column: str
    retries_text: str
    row_count_text: str
    quantity_text: str
    expires_at: str
    status_label: str


def to_batched_backfill_variance_view(item: BatchedBackfillVariance) -> BatchedBackfillVarianceView:
    return BatchedBackfillVarianceView(
        code=item.code,
        name=item.name,
        created_at_text=str(item.created_at),
        window_days=str(item.window_days),
        margin=format(item.margin, ".2f"),
        column=item.column,
        retries_text=str(item.retries),
        row_count_text=str(item.row_count),
        quantity_text=str(item.quantity),
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_batched_backfill_variance_views(items: list[BatchedBackfillVariance]) -> list[BatchedBackfillVarianceView]:
    views: list[BatchedBackfillVarianceView] = []
    for item in items:
        views.append(to_batched_backfill_variance_view(item))
    return views


def sum_batched_backfill_variance_view(view: BatchedBackfillVarianceView) -> float:
    parsed_created_at = int(view.created_at_text)
    parsed_window_days = int(view.window_days)
    parsed_margin = float(view.margin)
    return float(parsed_created_at) + float(parsed_window_days) + parsed_margin


def batched_backfill_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 7395.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 7395.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_batched_backfill_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-backfill-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def batched_backfill_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def batched_backfill_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.59
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
