"""Seasonal consumer lag reviews: the record, its validation rules, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.topic_metric.lenient_topic_metric import classify_lenient_topic_metric
from acme_data.domains.streaming.topic.topic_metric.scheduled_topic_forecast import ScheduledTopicForecast
from acme_data.kit.text import normalize


class SeasonalConsumerLagReviewStatus(StrEnum):
    """Where a seasonal consumer lag review is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class SeasonalConsumerLagReview:
    """A seasonal consumer lag review as the consumer lag team keeps it."""

    code: str
    label: str
    priority: int
    region: str
    name: str
    null_ratio: float
    sequence: int
    locale: str
    row_count: int
    starts_at: int
    schema_version: int
    status: SeasonalConsumerLagReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalConsumerLagReviewStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: SeasonalConsumerLagReviewStatus) -> bool:
        match self.status:
            case SeasonalConsumerLagReviewStatus.NEW:
                match next_:
                    case SeasonalConsumerLagReviewStatus.QUEUED | SeasonalConsumerLagReviewStatus.RUNNING:
                        return True
                return False
            case SeasonalConsumerLagReviewStatus.QUEUED:
                return next_ == SeasonalConsumerLagReviewStatus.DONE
            case SeasonalConsumerLagReviewStatus.RUNNING:
                return next_ == SeasonalConsumerLagReviewStatus.DONE or next_ == SeasonalConsumerLagReviewStatus.FAILED
            case SeasonalConsumerLagReviewStatus.DONE:
                match next_:
                    case SeasonalConsumerLagReviewStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalConsumerLagReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal consumer lag review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'seasonal consumer lag review'} {self.code}"

    def projected_load(self) -> float:
        return round(self.null_ratio * float(self.starts_at), 2)

    def copy(self) -> SeasonalConsumerLagReview:
        return SeasonalConsumerLagReview(
            code=self.code,
            label=self.label,
            priority=self.priority,
            region=self.region,
            name=self.name,
            null_ratio=self.null_ratio,
            sequence=self.sequence,
            locale=self.locale,
            row_count=self.row_count,
            starts_at=self.starts_at,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_seasonal_consumer_lag_review(code: str, label: str) -> SeasonalConsumerLagReview:
    """Starts a seasonal consumer lag review in status new."""
    return SeasonalConsumerLagReview(
        code=code,
        label=label,
        priority=0,
        region="",
        name="",
        null_ratio=0.0,
        sequence=0,
        locale="",
        row_count=0,
        starts_at=0,
        schema_version=0,
        status=SeasonalConsumerLagReviewStatus.NEW,
    )


class SeasonalConsumerLagReviewRule(Protocol):
    """A rule a seasonal consumer lag review must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalConsumerLagReview) -> list[str]: ...


@dataclass
class SeasonalConsumerLagReviewCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalConsumerLagReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalConsumerLagReviewRequiredCodeRule:
    message: str

    def check(self, item: SeasonalConsumerLagReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalConsumerLagReviewNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalConsumerLagReview) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalConsumerLagReviewValidator:
    """Runs every rule of a seasonal consumer lag review."""

    rules: list[SeasonalConsumerLagReviewRule]

    def validate(self, item: SeasonalConsumerLagReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalConsumerLagReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalConsumerLagReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_consumer_lag_review_validator() -> SeasonalConsumerLagReviewValidator:
    return SeasonalConsumerLagReviewValidator(
        rules=[SeasonalConsumerLagReviewCodePrefixRule(prefix="OPS"), SeasonalConsumerLagReviewRequiredCodeRule(message="seasonal consumer lag review needs this field"), SeasonalConsumerLagReviewNullRatioRangeRule(min=6.8, max=853.4)],
    )


def seasonal_consumer_lag_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 31972.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 31972.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_seasonal_consumer_lag_review_code(code: str) -> str:
    """Puts a seasonal consumer lag review code in its canonical SCLR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCLR-"):
        return clean
    return f"SCLR-{clean.replace(' ', '-')}"


def classify_seasonal_consumer_lag_review(score: float) -> str:
    """Names the band a seasonal consumer lag review score falls in."""
    if score < 35.8:
        return "elevated"
    if score < 41.4:
        return "low"
    if score < 57.7:
        return "high"
    return "medium"


def seasonal_consumer_lag_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def summarize_scheduled_topic_forecasts_for_review(items: list[ScheduledTopicForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_seasonal_consumer_lag_reviews_from_forecast(
    items: list[ScheduledTopicForecast],
) -> list[SeasonalConsumerLagReview]:
    out: list[SeasonalConsumerLagReview] = []
    for item in items:
        derived = new_seasonal_consumer_lag_review(item.code + "-plan", item.label())
        out.append(derived)
    return out


def settle_seasonal_consumer_lag_review(item: SeasonalConsumerLagReview) -> str:
    return classify_lenient_topic_metric(item.projected_load())
