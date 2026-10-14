"""Seasonal masking rule reviews: the record, its calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class SeasonalMaskingRuleReviewStatus(StrEnum):
    """Where a seasonal masking rule review is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SeasonalMaskingRuleReview:
    """A seasonal masking rule review. Its code is unique within a tenant."""

    code: str
    title: str
    description: str
    summary: str
    visible: bool
    owner_id: str
    amount: float
    status: SeasonalMaskingRuleReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalMaskingRuleReviewStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SeasonalMaskingRuleReviewStatus) -> bool:
        match self.status:
            case SeasonalMaskingRuleReviewStatus.OPEN:
                match next_:
                    case SeasonalMaskingRuleReviewStatus.REOPENED:
                        return True
                return False
            case SeasonalMaskingRuleReviewStatus.IN_REVIEW:
                return next_ == SeasonalMaskingRuleReviewStatus.REOPENED
            case SeasonalMaskingRuleReviewStatus.RESOLVED:
                match next_:
                    case SeasonalMaskingRuleReviewStatus.REOPENED | SeasonalMaskingRuleReviewStatus.ARCHIVED:
                        return True
                return False
            case SeasonalMaskingRuleReviewStatus.REOPENED:
                return next_ == SeasonalMaskingRuleReviewStatus.ARCHIVED
        return False

    def move_to(self, next_: SeasonalMaskingRuleReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal masking rule review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> SeasonalMaskingRuleReview:
        return SeasonalMaskingRuleReview(
            code=self.code,
            title=self.title,
            description=self.description,
            summary=self.summary,
            visible=self.visible,
            owner_id=self.owner_id,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_seasonal_masking_rule_review(code: str, title: str) -> SeasonalMaskingRuleReview:
    """Starts a seasonal masking rule review in status open."""
    return SeasonalMaskingRuleReview(
        code=code,
        title=title,
        description="",
        summary="",
        visible=False,
        owner_id="",
        amount=0.0,
        status=SeasonalMaskingRuleReviewStatus.OPEN,
    )


class SeasonalMaskingRuleReviewStep(Protocol):
    """One step of the seasonal masking rule review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalMaskingRuleReview, value: float) -> float: ...


@dataclass
class FlaggedSeasonalMaskingRuleReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalMaskingRuleReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredSeasonalMaskingRuleReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalMaskingRuleReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentSeasonalMaskingRuleReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalMaskingRuleReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleSeasonalMaskingRuleReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: SeasonalMaskingRuleReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumSeasonalMaskingRuleReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalMaskingRuleReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapSeasonalMaskingRuleReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalMaskingRuleReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SeasonalMaskingRuleReviewEngine:
    """Runs the seasonal masking rule review steps in order and keeps a trace of each."""

    steps: list[SeasonalMaskingRuleReviewStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SeasonalMaskingRuleReview) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalMaskingRuleReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_seasonal_masking_rule_review_engine(flags: Registry) -> SeasonalMaskingRuleReviewEngine:
    return SeasonalMaskingRuleReviewEngine(
        steps=[FlaggedSeasonalMaskingRuleReviewAdjuster(flags=flags, flag="seasonal-masking-rule-review-batched", percent=-2.5), TieredSeasonalMaskingRuleReviewAdjuster(bounds=[6210.0, 7614.0], rates=[0.93, 1.07]), PercentSeasonalMaskingRuleReviewAdjuster(percent=18.5), TitleSeasonalMaskingRuleReviewAdjuster(factors={"east": 1.34, "west": 1.4, "central": 1.38}), MinimumSeasonalMaskingRuleReviewAdjuster(minimum=15.3), CapSeasonalMaskingRuleReviewAdjuster(cap=12268.0)],
        trace=[],
        floor=3.0,
        ceiling=51598.4,
    )


@dataclass
class SeasonalMaskingRuleReviewView:
    """How screens and exports show a seasonal masking rule review."""

    code: str
    title: str
    description: str
    summary: str
    visible: str
    owner_id: str
    amount: str
    status_label: str


def to_seasonal_masking_rule_review_view(item: SeasonalMaskingRuleReview) -> SeasonalMaskingRuleReviewView:
    return SeasonalMaskingRuleReviewView(
        code=item.code,
        title=item.title,
        description=item.description,
        summary=item.summary,
        visible=f"{item.visible}",
        owner_id=item.owner_id,
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_masking_rule_review_views(
    items: list[SeasonalMaskingRuleReview],
) -> list[SeasonalMaskingRuleReviewView]:
    views: list[SeasonalMaskingRuleReviewView] = []
    for item in items:
        views.append(to_seasonal_masking_rule_review_view(item))
    return views


def sum_seasonal_masking_rule_review_view(view: SeasonalMaskingRuleReviewView) -> float:
    parsed_amount = float(view.amount)
    return parsed_amount


def seasonal_masking_rule_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 92102.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 92102.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_seasonal_masking_rule_review(score: float) -> str:
    """Names the band a seasonal masking rule review score falls in."""
    if score < 24.9:
        return "elevated"
    if score < 92.0:
        return "critical"
    if score < 96.2:
        return "ok"
    return "low"


def seasonal_masking_rule_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600
