"""Primary evaluation reviews: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryEvaluationReviewStatus(StrEnum):
    """Where a primary evaluation review is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PrimaryEvaluationReview:
    """A primary evaluation review as the evaluation team keeps it."""

    code: str
    title: str
    owner_id: str
    category: str
    margin: float
    dataset_id: str
    status: PrimaryEvaluationReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryEvaluationReviewStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PrimaryEvaluationReviewStatus) -> bool:
        match self.status:
            case PrimaryEvaluationReviewStatus.PLANNED:
                return next_ == PrimaryEvaluationReviewStatus.CANCELLED
            case PrimaryEvaluationReviewStatus.SCHEDULED:
                match next_:
                    case PrimaryEvaluationReviewStatus.COMPLETED | PrimaryEvaluationReviewStatus.CANCELLED:
                        return True
                return False
            case PrimaryEvaluationReviewStatus.IN_PROGRESS:
                match next_:
                    case PrimaryEvaluationReviewStatus.COMPLETED:
                        return True
                return False
            case PrimaryEvaluationReviewStatus.COMPLETED:
                match next_:
                    case PrimaryEvaluationReviewStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryEvaluationReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary evaluation review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return self.margin

    def copy(self) -> PrimaryEvaluationReview:
        return PrimaryEvaluationReview(
            code=self.code,
            title=self.title,
            owner_id=self.owner_id,
            category=self.category,
            margin=self.margin,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_primary_evaluation_review(code: str, title: str) -> PrimaryEvaluationReview:
    """Starts a primary evaluation review in status planned."""
    return PrimaryEvaluationReview(
        code=code,
        title=title,
        owner_id="",
        category="",
        margin=0.0,
        dataset_id="",
        status=PrimaryEvaluationReviewStatus.PLANNED,
    )


class PrimaryEvaluationReviewRule(Protocol):
    """A rule a primary evaluation review must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryEvaluationReview) -> list[str]: ...


@dataclass
class PrimaryEvaluationReviewCategoryLengthRule:
    max_length: int

    def check(self, item: PrimaryEvaluationReview) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryEvaluationReviewRequiredCodeRule:
    message: str

    def check(self, item: PrimaryEvaluationReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryEvaluationReviewOwnerIdLengthRule:
    max_length: int

    def check(self, item: PrimaryEvaluationReview) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryEvaluationReviewCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryEvaluationReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryEvaluationReviewValidator:
    """Runs every rule of a primary evaluation review."""

    rules: list[PrimaryEvaluationReviewRule]

    def validate(self, item: PrimaryEvaluationReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryEvaluationReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryEvaluationReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_evaluation_review_validator() -> PrimaryEvaluationReviewValidator:
    return PrimaryEvaluationReviewValidator(
        rules=[PrimaryEvaluationReviewCategoryLengthRule(max_length=32), PrimaryEvaluationReviewRequiredCodeRule(message="primary evaluation review needs an entry"), PrimaryEvaluationReviewOwnerIdLengthRule(max_length=1000), PrimaryEvaluationReviewCodePrefixRule(prefix="ACM")],
    )


class PrimaryEvaluationReviewModifier(Protocol):
    """One step of the primary evaluation review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryEvaluationReview, value: float) -> float: ...


@dataclass
class PercentPrimaryEvaluationReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryEvaluationReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPrimaryEvaluationReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryEvaluationReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PrimaryEvaluationReviewMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: PrimaryEvaluationReview, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class FlaggedPrimaryEvaluationReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryEvaluationReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPrimaryEvaluationReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryEvaluationReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredPrimaryEvaluationReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryEvaluationReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PrimaryEvaluationReviewEngine:
    """Runs the primary evaluation review steps in order and keeps a trace of each."""

    steps: list[PrimaryEvaluationReviewModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryEvaluationReview) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryEvaluationReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_evaluation_review_engine(flags: Registry) -> PrimaryEvaluationReviewEngine:
    return PrimaryEvaluationReviewEngine(
        steps=[PercentPrimaryEvaluationReviewAdjuster(percent=8.4), MinimumPrimaryEvaluationReviewAdjuster(minimum=45.1), PrimaryEvaluationReviewMarginOffsetAdjuster(weight=0.99), FlaggedPrimaryEvaluationReviewAdjuster(flags=flags, flag="primary-evaluation-review-rolling", percent=-0.5), CapPrimaryEvaluationReviewAdjuster(cap=12854.0), TieredPrimaryEvaluationReviewAdjuster(bounds=[5300.0, 9080.0], rates=[1.19, 0.95])],
        trace=[],
        floor=4.6,
        ceiling=15670.6,
    )


@dataclass
class PrimaryEvaluationReviewView:
    """How screens and exports show a primary evaluation review."""

    code_text: str
    title: str
    owner_id_text: str
    category: str
    margin: str
    dataset_id: str
    status_label: str


def to_primary_evaluation_review_view(item: PrimaryEvaluationReview) -> PrimaryEvaluationReviewView:
    return PrimaryEvaluationReviewView(
        code_text=truncate(item.code, 80),
        title=item.title,
        owner_id_text=truncate(item.owner_id, 40),
        category=item.category,
        margin=format(item.margin, ".2f"),
        dataset_id=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_primary_evaluation_review_views(items: list[PrimaryEvaluationReview]) -> list[PrimaryEvaluationReviewView]:
    views: list[PrimaryEvaluationReviewView] = []
    for item in items:
        views.append(to_primary_evaluation_review_view(item))
    return views


def sum_primary_evaluation_review_view(view: PrimaryEvaluationReviewView) -> float:
    parsed_margin = float(view.margin)
    return parsed_margin


@dataclass
class PrimaryEvaluationReviewReport:
    """Totals of primary evaluation reviews by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_primary_evaluation_review_report(
    title: str,
    items: list[PrimaryEvaluationReview],
    clock: Clock,
) -> PrimaryEvaluationReviewReport:
    groups: dict[str, list[PrimaryEvaluationReview]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryEvaluationReview] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return PrimaryEvaluationReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_primary_evaluation_review(score: float) -> str:
    """Names the band a primary evaluation review score falls in."""
    if score < 1.6:
        return "elevated"
    if score < 19.1:
        return "minimal"
    if score < 50.0:
        return "critical"
    if score < 63.2:
        return "high"
    return "low"


def probe_primary_evaluation_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-evaluation-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def primary_evaluation_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.59
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
