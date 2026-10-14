"""Weighted certification reviews: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.proposal.batched_certification_rollup import (
    BatchedCertificationRollup,
)
from acme_data.domains.catalogops.certification.proposal.certification_proposal import certification_proposal_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedCertificationReviewStatus(StrEnum):
    """Where a weighted certification review is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WeightedCertificationReview:
    """A weighted certification review as the certification team keeps it."""

    code: str
    name: str
    quantity: int
    approved: bool
    tags: list[str]
    capacity: int
    label: str
    feature_name: str
    status: WeightedCertificationReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedCertificationReviewStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WeightedCertificationReviewStatus) -> bool:
        match self.status:
            case WeightedCertificationReviewStatus.PLANNED:
                return next_ == WeightedCertificationReviewStatus.CANCELLED
            case WeightedCertificationReviewStatus.SCHEDULED:
                return next_ == WeightedCertificationReviewStatus.IN_PROGRESS or next_ == WeightedCertificationReviewStatus.CANCELLED
            case WeightedCertificationReviewStatus.IN_PROGRESS:
                return next_ == WeightedCertificationReviewStatus.COMPLETED or next_ == WeightedCertificationReviewStatus.CANCELLED
            case WeightedCertificationReviewStatus.COMPLETED:
                match next_:
                    case WeightedCertificationReviewStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedCertificationReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted certification review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_total(self) -> float:
        return round(float(self.quantity) + float(self.capacity), 2)

    def copy(self) -> WeightedCertificationReview:
        return WeightedCertificationReview(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            approved=self.approved,
            tags=self.tags,
            capacity=self.capacity,
            label=self.label,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_weighted_certification_review(code: str, name: str) -> WeightedCertificationReview:
    """Starts a weighted certification review in status planned."""
    return WeightedCertificationReview(
        code=code,
        name=name,
        quantity=0,
        approved=False,
        tags=[],
        capacity=0,
        label="",
        feature_name="",
        status=WeightedCertificationReviewStatus.PLANNED,
    )


class WeightedCertificationReviewRule(Protocol):
    """A rule a weighted certification review must pass. Check returns its problems, or none."""

    def check(self, item: WeightedCertificationReview) -> list[str]: ...


@dataclass
class WeightedCertificationReviewQuantityRangeRule:
    min: int
    max: int

    def check(self, item: WeightedCertificationReview) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedCertificationReviewRequiredCodeRule:
    message: str

    def check(self, item: WeightedCertificationReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedCertificationReviewRequiredNameRule:
    message: str

    def check(self, item: WeightedCertificationReview) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedCertificationReviewApprovedGuardRule:
    limit: int

    def check(self, item: WeightedCertificationReview) -> list[str]:
        if item.approved and item.quantity > self.limit:
            return [f"quantity {item.quantity} exceeds {self.limit} while approved"]
        return []


@dataclass
class WeightedCertificationReviewValidator:
    """Runs every rule of a weighted certification review."""

    rules: list[WeightedCertificationReviewRule]

    def validate(self, item: WeightedCertificationReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedCertificationReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedCertificationReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_certification_review_validator() -> WeightedCertificationReviewValidator:
    return WeightedCertificationReviewValidator(
        rules=[WeightedCertificationReviewQuantityRangeRule(min=32, max=120), WeightedCertificationReviewRequiredCodeRule(message="weighted certification review needs a value"), WeightedCertificationReviewRequiredNameRule(message="weighted certification review needs an entry"), WeightedCertificationReviewApprovedGuardRule(limit=120)],
    )


class WeightedCertificationReviewFactor(Protocol):
    """One step of the weighted certification review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedCertificationReview, value: float) -> float: ...


@dataclass
class PercentWeightedCertificationReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedCertificationReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapWeightedCertificationReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedCertificationReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WeightedCertificationReviewQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: WeightedCertificationReview, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class TieredWeightedCertificationReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedCertificationReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class WeightedCertificationReviewEngine:
    """Runs the weighted certification review steps in order and keeps a trace of each."""

    steps: list[WeightedCertificationReviewFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedCertificationReview) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[WeightedCertificationReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_certification_review_engine() -> WeightedCertificationReviewEngine:
    return WeightedCertificationReviewEngine(
        steps=[PercentWeightedCertificationReviewAdjuster(percent=-23.5), CapWeightedCertificationReviewAdjuster(cap=11297.0), WeightedCertificationReviewQuantityOffsetAdjuster(weight=0.62), TieredWeightedCertificationReviewAdjuster(bounds=[237.0, 5275.0, 6904.0], rates=[1.07, 0.94, 0.82])],
        trace=[],
        floor=2.0,
        ceiling=88960.2,
    )


@dataclass
class WeightedCertificationReviewView:
    """How screens and exports show a weighted certification review."""

    code: str
    name: str
    quantity: str
    approved: str
    capacity_text: str
    label: str
    feature_name: str
    status_label: str


def to_weighted_certification_review_view(item: WeightedCertificationReview) -> WeightedCertificationReviewView:
    return WeightedCertificationReviewView(
        code=item.code,
        name=item.name,
        quantity=str(item.quantity),
        approved=f"{item.approved}",
        capacity_text=str(item.capacity),
        label=truncate(item.label, 120),
        feature_name=truncate(item.feature_name, 80),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_certification_review_views(
    items: list[WeightedCertificationReview],
) -> list[WeightedCertificationReviewView]:
    views: list[WeightedCertificationReviewView] = []
    for item in items:
        views.append(to_weighted_certification_review_view(item))
    return views


def sum_weighted_certification_review_view(view: WeightedCertificationReviewView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_capacity = int(view.capacity_text)
    return float(parsed_quantity) + float(parsed_capacity)


@dataclass
class WeightedCertificationReviewReport:
    """Totals of weighted certification reviews by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_weighted_certification_review_report(
    title: str,
    items: list[WeightedCertificationReview],
    clock: Clock,
) -> WeightedCertificationReviewReport:
    groups: dict[str, list[WeightedCertificationReview]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedCertificationReview] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return WeightedCertificationReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_weighted_certification_review(score: float) -> str:
    """Names the band a weighted certification review score falls in."""
    if score < 24.2:
        return "medium"
    if score < 54.6:
        return "critical"
    if score < 64.5:
        return "elevated"
    return "low"


def merge_weighted_certification_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_weighted_certification_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-certification-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_batched_certification_rollups_for_review(items: list[BatchedCertificationRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_weighted_certification_reviews_from_rollup(
    items: list[BatchedCertificationRollup],
) -> list[WeightedCertificationReview]:
    out: list[WeightedCertificationReview] = []
    for item in items:
        derived = new_weighted_certification_review(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def merge_weighted_certification_review(item: WeightedCertificationReview) -> str:
    return certification_proposal_bucket(item.effective_total())
