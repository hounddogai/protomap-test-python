"""Batched incident reviews: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.adjustment.pending_incident_digest import pending_incident_digest_weight
from acme_data.domains.quality.incident.adjustment.primary_incident_agreement import PrimaryIncidentAgreement
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class BatchedIncidentReviewStatus(StrEnum):
    """Where a batched incident review is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BatchedIncidentReview:
    """The record of a batched incident review and its current status."""

    code: str
    name: str
    summary: str
    retries: int
    maximum: float
    external_ref: str
    window_days: int
    reviewer: str
    channel: str
    ratio: float
    threshold: float
    status: BatchedIncidentReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedIncidentReviewStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BatchedIncidentReviewStatus) -> bool:
        match self.status:
            case BatchedIncidentReviewStatus.PROPOSED:
                match next_:
                    case BatchedIncidentReviewStatus.REJECTED | BatchedIncidentReviewStatus.WITHDRAWN:
                        return True
                return False
            case BatchedIncidentReviewStatus.APPROVED:
                match next_:
                    case BatchedIncidentReviewStatus.REJECTED | BatchedIncidentReviewStatus.WITHDRAWN:
                        return True
                return False
            case BatchedIncidentReviewStatus.REJECTED:
                match next_:
                    case BatchedIncidentReviewStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedIncidentReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched incident review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_exposure(self) -> float:
        return round(self.ratio + float(self.window_days), 2)

    def copy(self) -> BatchedIncidentReview:
        return BatchedIncidentReview(
            code=self.code,
            name=self.name,
            summary=self.summary,
            retries=self.retries,
            maximum=self.maximum,
            external_ref=self.external_ref,
            window_days=self.window_days,
            reviewer=self.reviewer,
            channel=self.channel,
            ratio=self.ratio,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_batched_incident_review(code: str, name: str) -> BatchedIncidentReview:
    """Starts a batched incident review in status proposed."""
    return BatchedIncidentReview(
        code=code,
        name=name,
        summary="",
        retries=0,
        maximum=0.0,
        external_ref="",
        window_days=0,
        reviewer="",
        channel="",
        ratio=0.0,
        threshold=0.0,
        status=BatchedIncidentReviewStatus.PROPOSED,
    )


class BatchedIncidentReviewRule(Protocol):
    """A rule a batched incident review must pass. Check returns its problems, or none."""

    def check(self, item: BatchedIncidentReview) -> list[str]: ...


@dataclass
class BatchedIncidentReviewNameLengthRule:
    max_length: int

    def check(self, item: BatchedIncidentReview) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedIncidentReviewMaximumRangeRule:
    min: float
    max: float

    def check(self, item: BatchedIncidentReview) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class BatchedIncidentReviewWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: BatchedIncidentReview) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedIncidentReviewValidator:
    """Runs every rule of a batched incident review."""

    rules: list[BatchedIncidentReviewRule]

    def validate(self, item: BatchedIncidentReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedIncidentReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedIncidentReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_incident_review_validator() -> BatchedIncidentReviewValidator:
    return BatchedIncidentReviewValidator(
        rules=[BatchedIncidentReviewNameLengthRule(max_length=3600), BatchedIncidentReviewMaximumRangeRule(min=1.5, max=1930.7), BatchedIncidentReviewWindowDaysRangeRule(min=64, max=120)],
    )


class BatchedIncidentReviewFactor(Protocol):
    """One step of the batched incident review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedIncidentReview, value: float) -> float: ...


@dataclass
class TieredBatchedIncidentReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedIncidentReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumBatchedIncidentReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedIncidentReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ChannelBatchedIncidentReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: BatchedIncidentReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentBatchedIncidentReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedIncidentReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingBatchedIncidentReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedIncidentReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedIncidentReviewThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: BatchedIncidentReview, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class BatchedIncidentReviewEngine:
    """Runs the batched incident review steps in order and keeps a trace of each."""

    steps: list[BatchedIncidentReviewFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedIncidentReview) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[BatchedIncidentReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_incident_review_engine() -> BatchedIncidentReviewEngine:
    return BatchedIncidentReviewEngine(
        steps=[TieredBatchedIncidentReviewAdjuster(bounds=[6043.0, 6453.0], rates=[0.96, 0.8]), MinimumBatchedIncidentReviewAdjuster(minimum=44.6), ChannelBatchedIncidentReviewAdjuster(factors={"east": 0.9}), PercentBatchedIncidentReviewAdjuster(percent=-24.1), RoundingBatchedIncidentReviewAdjuster(step=5.0), BatchedIncidentReviewThresholdOffsetAdjuster(weight=1.22)],
        trace=[],
        floor=0.3,
        ceiling=9954.4,
    )


@dataclass
class BatchedIncidentReviewView:
    """How screens and exports show a batched incident review."""

    code: str
    name: str
    summary: str
    retries: str
    maximum_text: str
    external_ref_text: str
    window_days: str
    reviewer_text: str
    channel_text: str
    ratio: str
    threshold_text: str
    status_label: str


def to_batched_incident_review_view(item: BatchedIncidentReview) -> BatchedIncidentReviewView:
    return BatchedIncidentReviewView(
        code=truncate(item.code, 40),
        name=item.name,
        summary=item.summary,
        retries=str(item.retries),
        maximum_text=format(item.maximum, ".2f"),
        external_ref_text=item.external_ref,
        window_days=str(item.window_days),
        reviewer_text=item.reviewer,
        channel_text=item.channel,
        ratio=format(item.ratio, ".2f"),
        threshold_text=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_batched_incident_review_views(items: list[BatchedIncidentReview]) -> list[BatchedIncidentReviewView]:
    views: list[BatchedIncidentReviewView] = []
    for item in items:
        views.append(to_batched_incident_review_view(item))
    return views


def sum_batched_incident_review_view(view: BatchedIncidentReviewView) -> float:
    parsed_retries = int(view.retries)
    parsed_maximum = float(view.maximum_text)
    parsed_window_days = int(view.window_days)
    return float(parsed_retries) + parsed_maximum + float(parsed_window_days)


def probe_batched_incident_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-incident-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_batched_incident_review_code(code: str) -> str:
    """Puts a batched incident review code in its canonical BIR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BIR-"):
        return clean
    return f"BIR-{clean.replace(' ', '-')}"


def batched_incident_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def classify_batched_incident_review(score: float) -> str:
    """Names the band a batched incident review score falls in."""
    if score < 6.0:
        return "ok"
    if score < 16.1:
        return "watch"
    if score < 19.7:
        return "low"
    if score < 84.4:
        return "elevated"
    return "high"


def summarize_primary_incident_agreements_for_review(items: list[PrimaryIncidentAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_batched_incident_reviews_from_agreement(
    items: list[PrimaryIncidentAgreement],
) -> list[BatchedIncidentReview]:
    out: list[BatchedIncidentReview] = []
    for item in items:
        derived = new_batched_incident_review(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def derive_batched_incident_review(item: BatchedIncidentReview) -> float:
    return pending_incident_digest_weight(2, True)
