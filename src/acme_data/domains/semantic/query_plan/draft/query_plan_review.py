"""Query plan reviews: the record, its calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class QueryPlanReviewStatus(StrEnum):
    """Where a query plan review is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class QueryPlanReview:
    """A query plan review. Its code is unique within a tenant."""

    code: str
    title: str
    ends_at: int
    currency: str
    version: int
    visible: bool
    watermark: int
    status: QueryPlanReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanReviewStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanReviewStatus) -> bool:
        match self.status:
            case QueryPlanReviewStatus.CREATED:
                match next_:
                    case QueryPlanReviewStatus.VALIDATED | QueryPlanReviewStatus.PUBLISHED:
                        return True
                return False
            case QueryPlanReviewStatus.VALIDATED:
                return next_ == QueryPlanReviewStatus.PUBLISHED
            case QueryPlanReviewStatus.PUBLISHED:
                return next_ == QueryPlanReviewStatus.RETIRED
        return False

    def move_to(self, next_: QueryPlanReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_value(self) -> float:
        return round(float(self.ends_at) * float(self.watermark), 2)

    def copy(self) -> QueryPlanReview:
        return QueryPlanReview(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            currency=self.currency,
            version=self.version,
            visible=self.visible,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_query_plan_review(code: str, title: str) -> QueryPlanReview:
    """Starts a query plan review in status created."""
    return QueryPlanReview(
        code=code,
        title=title,
        ends_at=0,
        currency="",
        version=0,
        visible=False,
        watermark=0,
        status=QueryPlanReviewStatus.CREATED,
    )


class QueryPlanReviewModifier(Protocol):
    """One step of the query plan review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryPlanReview, value: float) -> float: ...


@dataclass
class TitleQueryPlanReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: QueryPlanReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentQueryPlanReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryPlanReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapQueryPlanReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QueryPlanReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class QueryPlanReviewWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: QueryPlanReview, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class QueryPlanReviewEngine:
    """Runs the query plan review steps in order and keeps a trace of each."""

    steps: list[QueryPlanReviewModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: QueryPlanReview) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QueryPlanReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_query_plan_review_engine() -> QueryPlanReviewEngine:
    return QueryPlanReviewEngine(
        steps=[TitleQueryPlanReviewAdjuster(factors={"central": 1.05}), PercentQueryPlanReviewAdjuster(percent=18.3), CapQueryPlanReviewAdjuster(cap=20390.0), QueryPlanReviewWatermarkOffsetAdjuster(weight=1.22)],
        trace=[],
        floor=3.5,
        ceiling=55981.0,
    )


@dataclass
class QueryPlanReviewView:
    """How screens and exports show a query plan review."""

    code_text: str
    title_text: str
    ends_at: str
    currency: str
    version: str
    visible_text: str
    watermark: str
    status_label: str


def to_query_plan_review_view(item: QueryPlanReview) -> QueryPlanReviewView:
    return QueryPlanReviewView(
        code_text=truncate(item.code, 64),
        title_text=truncate(item.title, 80),
        ends_at=str(item.ends_at),
        currency=item.currency,
        version=str(item.version),
        visible_text=f"{item.visible}",
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_query_plan_review_views(items: list[QueryPlanReview]) -> list[QueryPlanReviewView]:
    views: list[QueryPlanReviewView] = []
    for item in items:
        views.append(to_query_plan_review_view(item))
    return views


def sum_query_plan_review_view(view: QueryPlanReviewView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_version = int(view.version)
    parsed_watermark = int(view.watermark)
    return float(parsed_ends_at) + float(parsed_version) + float(parsed_watermark)


def query_plan_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def probe_query_plan_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("query-plan-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_query_plan_review(score: float) -> str:
    """Names the band a query plan review score falls in."""
    if score < 13.6:
        return "watch"
    if score < 48.3:
        return "elevated"
    if score < 82.5:
        return "critical"
    return "ok"


def query_plan_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 28151.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 28151.0:
            break
        spent += amount
        accepted += 1
    return accepted
