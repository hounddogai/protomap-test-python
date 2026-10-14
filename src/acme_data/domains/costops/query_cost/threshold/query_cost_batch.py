"""Query cost batches: the record, its calculation, views, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.claim.manual_query_cost_target import (
    ManualQueryCostTarget,
    manual_query_cost_target_bucket,
)
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class QueryCostBatchStatus(StrEnum):
    """Where a query cost batch is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class QueryCostBatch:
    """A query cost batch as the query cost team keeps it."""

    code: str
    title: str
    name: str
    quantity: int
    category: str
    archived: bool
    expires_at: int
    region: str
    active: bool
    limit: int
    duration_minutes: int
    status: QueryCostBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostBatchStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: QueryCostBatchStatus) -> bool:
        match self.status:
            case QueryCostBatchStatus.IDLE:
                return next_ == QueryCostBatchStatus.STOPPED
            case QueryCostBatchStatus.WARMING:
                match next_:
                    case QueryCostBatchStatus.DRAINING:
                        return True
                return False
            case QueryCostBatchStatus.READY:
                match next_:
                    case QueryCostBatchStatus.DRAINING | QueryCostBatchStatus.STOPPED:
                        return True
                return False
            case QueryCostBatchStatus.DRAINING:
                match next_:
                    case QueryCostBatchStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: QueryCostBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_value(self) -> float:
        return round(float(self.limit) + float(self.quantity), 2)

    def copy(self) -> QueryCostBatch:
        return QueryCostBatch(
            code=self.code,
            title=self.title,
            name=self.name,
            quantity=self.quantity,
            category=self.category,
            archived=self.archived,
            expires_at=self.expires_at,
            region=self.region,
            active=self.active,
            limit=self.limit,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_query_cost_batch(code: str, title: str) -> QueryCostBatch:
    """Starts a query cost batch in status idle."""
    return QueryCostBatch(
        code=code,
        title=title,
        name="",
        quantity=0,
        category="",
        archived=False,
        expires_at=0,
        region="",
        active=False,
        limit=0,
        duration_minutes=0,
        status=QueryCostBatchStatus.IDLE,
    )


class QueryCostBatchStep(Protocol):
    """One step of the query cost batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryCostBatch, value: float) -> float: ...


@dataclass
class QueryCostBatchQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: QueryCostBatch, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class FlaggedQueryCostBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QueryCostBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentQueryCostBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryCostBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingQueryCostBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QueryCostBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class QueryCostBatchEngine:
    """Runs the query cost batch steps in order and keeps a trace of each."""

    steps: list[QueryCostBatchStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: QueryCostBatch) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[QueryCostBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_query_cost_batch_engine(flags: Registry) -> QueryCostBatchEngine:
    return QueryCostBatchEngine(
        steps=[QueryCostBatchQuantityOffsetAdjuster(weight=1.33), FlaggedQueryCostBatchAdjuster(flags=flags, flag="query-cost-batch-weighted", percent=1.3), PercentQueryCostBatchAdjuster(percent=5.1), RoundingQueryCostBatchAdjuster(step=0.25)],
        trace=[],
        floor=3.7,
        ceiling=71252.0,
    )


@dataclass
class QueryCostBatchView:
    """How screens and exports show a query cost batch."""

    code_text: str
    title: str
    name: str
    quantity: str
    category: str
    archived: str
    expires_at: str
    region: str
    active: str
    limit: str
    duration_minutes: str
    status_label: str


def to_query_cost_batch_view(item: QueryCostBatch) -> QueryCostBatchView:
    return QueryCostBatchView(
        code_text=item.code,
        title=item.title,
        name=item.name,
        quantity=str(item.quantity),
        category=truncate(item.category, 120),
        archived=f"{item.archived}",
        expires_at=str(item.expires_at),
        region=truncate(item.region, 120),
        active=f"{item.active}",
        limit=str(item.limit),
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_query_cost_batch_views(items: list[QueryCostBatch]) -> list[QueryCostBatchView]:
    views: list[QueryCostBatchView] = []
    for item in items:
        views.append(to_query_cost_batch_view(item))
    return views


def sum_query_cost_batch_view(view: QueryCostBatchView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_expires_at = int(view.expires_at)
    parsed_limit = int(view.limit)
    return float(parsed_quantity) + float(parsed_expires_at) + float(parsed_limit)


def classify_query_cost_batch(score: float) -> str:
    """Names the band a query cost batch score falls in."""
    if score < 23.8:
        return "critical"
    if score < 66.1:
        return "high"
    if score < 85.9:
        return "watch"
    if score < 92.4:
        return "elevated"
    return "low"


def probe_query_cost_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("query-cost-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_manual_query_cost_targets_for_batch(items: list[ManualQueryCostTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_query_cost_batches_from_target(items: list[ManualQueryCostTarget]) -> list[QueryCostBatch]:
    out: list[QueryCostBatch] = []
    for item in items:
        derived = new_query_cost_batch(item.code + "-draft", item.label())
        out.append(derived)
    return out


def rank_query_cost_batch(item: QueryCostBatch) -> str:
    return manual_query_cost_target_bucket(item.net_value())
