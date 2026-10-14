"""Fallback snapshot reviews: the record, its validation rules, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.checkpoint.notebook_exception import (
    NotebookException,
    classify_notebook_exception,
)
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class FallbackSnapshotReviewStatus(StrEnum):
    """Where a fallback snapshot review is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FallbackSnapshotReview:
    """A fallback snapshot review. Its code is unique within a tenant."""

    code: str
    title: str
    channel: str
    cost: float
    batch_size: int
    status: FallbackSnapshotReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackSnapshotReviewStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FallbackSnapshotReviewStatus) -> bool:
        match self.status:
            case FallbackSnapshotReviewStatus.OPEN:
                match next_:
                    case FallbackSnapshotReviewStatus.IN_REVIEW:
                        return True
                return False
            case FallbackSnapshotReviewStatus.IN_REVIEW:
                match next_:
                    case FallbackSnapshotReviewStatus.RESOLVED | FallbackSnapshotReviewStatus.REOPENED:
                        return True
                return False
            case FallbackSnapshotReviewStatus.RESOLVED:
                match next_:
                    case FallbackSnapshotReviewStatus.ARCHIVED:
                        return True
                return False
            case FallbackSnapshotReviewStatus.REOPENED:
                return next_ == FallbackSnapshotReviewStatus.ARCHIVED
        return False

    def move_to(self, next_: FallbackSnapshotReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback snapshot review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_value(self) -> float:
        return round(self.cost - float(self.batch_size), 2)

    def copy(self) -> FallbackSnapshotReview:
        return FallbackSnapshotReview(
            code=self.code,
            title=self.title,
            channel=self.channel,
            cost=self.cost,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_fallback_snapshot_review(code: str, title: str) -> FallbackSnapshotReview:
    """Starts a fallback snapshot review in status open."""
    return FallbackSnapshotReview(
        code=code,
        title=title,
        channel="",
        cost=0.0,
        batch_size=0,
        status=FallbackSnapshotReviewStatus.OPEN,
    )


class FallbackSnapshotReviewRule(Protocol):
    """A rule a fallback snapshot review must pass. Check returns its problems, or none."""

    def check(self, item: FallbackSnapshotReview) -> list[str]: ...


@dataclass
class FallbackSnapshotReviewBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: FallbackSnapshotReview) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackSnapshotReviewTitleLengthRule:
    max_length: int

    def check(self, item: FallbackSnapshotReview) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackSnapshotReviewCostRangeRule:
    min: float
    max: float

    def check(self, item: FallbackSnapshotReview) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackSnapshotReviewAllowedCodeRule:
    allowed: list[str]

    def check(self, item: FallbackSnapshotReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class FallbackSnapshotReviewValidator:
    """Runs every rule of a fallback snapshot review."""

    rules: list[FallbackSnapshotReviewRule]

    def validate(self, item: FallbackSnapshotReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackSnapshotReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackSnapshotReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_snapshot_review_validator() -> FallbackSnapshotReviewValidator:
    return FallbackSnapshotReviewValidator(
        rules=[FallbackSnapshotReviewBatchSizeRangeRule(min=32, max=80), FallbackSnapshotReviewTitleLengthRule(max_length=1000), FallbackSnapshotReviewCostRangeRule(min=1.9, max=4467.4), FallbackSnapshotReviewAllowedCodeRule(allowed=["lenient", "legacy", "manual"])],
    )


class FallbackSnapshotReviewStep(Protocol):
    """One step of the fallback snapshot review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackSnapshotReview, value: float) -> float: ...


@dataclass
class PercentFallbackSnapshotReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackSnapshotReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredFallbackSnapshotReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackSnapshotReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingFallbackSnapshotReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackSnapshotReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedFallbackSnapshotReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackSnapshotReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapFallbackSnapshotReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackSnapshotReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FallbackSnapshotReviewEngine:
    """Runs the fallback snapshot review steps in order and keeps a trace of each."""

    steps: list[FallbackSnapshotReviewStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FallbackSnapshotReview) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[FallbackSnapshotReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_fallback_snapshot_review_engine(flags: Registry) -> FallbackSnapshotReviewEngine:
    return FallbackSnapshotReviewEngine(
        steps=[PercentFallbackSnapshotReviewAdjuster(percent=11.7), TieredFallbackSnapshotReviewAdjuster(bounds=[1295.0, 6545.0, 9160.0, 9186.0], rates=[1.19, 1.03, 1.09, 1.1]), RoundingFallbackSnapshotReviewAdjuster(step=5.0), FlaggedFallbackSnapshotReviewAdjuster(flags=flags, flag="fallback-snapshot-review-capped", percent=9.8), CapFallbackSnapshotReviewAdjuster(cap=735.0)],
        trace=[],
        floor=2.1,
        ceiling=87425.2,
    )


def normalize_fallback_snapshot_review_code(code: str) -> str:
    """Puts a fallback snapshot review code in its canonical FSR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FSR-"):
        return clean
    return f"FSR-{clean.replace(' ', '-')}"


def fallback_snapshot_review_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_fallback_snapshot_review(score: float) -> str:
    """Names the band a fallback snapshot review score falls in."""
    if score < 59.8:
        return "medium"
    if score < 61.6:
        return "low"
    if score < 97.0:
        return "ok"
    return "critical"


def summarize_notebook_exceptions_for_review(items: list[NotebookException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_fallback_snapshot_reviews_from_exception(items: list[NotebookException]) -> list[FallbackSnapshotReview]:
    out: list[FallbackSnapshotReview] = []
    for item in items:
        derived = new_fallback_snapshot_review(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def classify_fallback_snapshot_review_extra(item: FallbackSnapshotReview) -> str:
    return classify_notebook_exception(item.effective_value())
