"""Adaptive query cost reviews: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class AdaptiveQueryCostReviewStatus(StrEnum):
    """Where a adaptive query cost review is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AdaptiveQueryCostReview:
    """The record of a adaptive query cost review and its current status."""

    code: str
    label: str
    job_id: str
    watermark: int
    version: int
    status: AdaptiveQueryCostReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveQueryCostReviewStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveQueryCostReviewStatus) -> bool:
        match self.status:
            case AdaptiveQueryCostReviewStatus.DRAFT:
                return next_ == AdaptiveQueryCostReviewStatus.PENDING or next_ == AdaptiveQueryCostReviewStatus.CLOSED
            case AdaptiveQueryCostReviewStatus.PENDING:
                match next_:
                    case AdaptiveQueryCostReviewStatus.CLOSED:
                        return True
                return False
            case AdaptiveQueryCostReviewStatus.ACTIVE:
                match next_:
                    case AdaptiveQueryCostReviewStatus.CLOSED:
                        return True
                return False
            case AdaptiveQueryCostReviewStatus.SUSPENDED:
                match next_:
                    case AdaptiveQueryCostReviewStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveQueryCostReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive query cost review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_load(self) -> float:
        return round(float(self.version) * float(self.watermark), 2)

    def copy(self) -> AdaptiveQueryCostReview:
        return AdaptiveQueryCostReview(
            code=self.code,
            label=self.label,
            job_id=self.job_id,
            watermark=self.watermark,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_query_cost_review(code: str, label: str) -> AdaptiveQueryCostReview:
    """Starts a adaptive query cost review in status draft."""
    return AdaptiveQueryCostReview(
        code=code,
        label=label,
        job_id="",
        watermark=0,
        version=0,
        status=AdaptiveQueryCostReviewStatus.DRAFT,
    )


class AdaptiveQueryCostReviewRule(Protocol):
    """A rule a adaptive query cost review must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveQueryCostReview) -> list[str]: ...


@dataclass
class AdaptiveQueryCostReviewAllowedLabelRule:
    allowed: list[str]

    def check(self, item: AdaptiveQueryCostReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is below minimum"]
        return []


@dataclass
class AdaptiveQueryCostReviewRequiredJobIdRule:
    message: str

    def check(self, item: AdaptiveQueryCostReview) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveQueryCostReviewLabelLengthRule:
    max_length: int

    def check(self, item: AdaptiveQueryCostReview) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveQueryCostReviewVersionRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveQueryCostReview) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveQueryCostReviewJobIdLengthRule:
    max_length: int

    def check(self, item: AdaptiveQueryCostReview) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveQueryCostReviewCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveQueryCostReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveQueryCostReviewValidator:
    """Runs every rule of a adaptive query cost review."""

    rules: list[AdaptiveQueryCostReviewRule]

    def validate(self, item: AdaptiveQueryCostReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveQueryCostReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveQueryCostReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_query_cost_review_validator() -> AdaptiveQueryCostReviewValidator:
    return AdaptiveQueryCostReviewValidator(
        rules=[AdaptiveQueryCostReviewAllowedLabelRule(allowed=["scheduled", "seasonal", "global"]), AdaptiveQueryCostReviewRequiredJobIdRule(message="adaptive query cost review needs a value"), AdaptiveQueryCostReviewLabelLengthRule(max_length=32), AdaptiveQueryCostReviewVersionRangeRule(min=32, max=80), AdaptiveQueryCostReviewJobIdLengthRule(max_length=32), AdaptiveQueryCostReviewCodePrefixRule(prefix="X")],
    )


class AdaptiveQueryCostReviewModifier(Protocol):
    """One step of the adaptive query cost review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveQueryCostReview, value: float) -> float: ...


@dataclass
class FlaggedAdaptiveQueryCostReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveQueryCostReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentAdaptiveQueryCostReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveQueryCostReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAdaptiveQueryCostReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveQueryCostReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveQueryCostReviewEngine:
    """Runs the adaptive query cost review steps in order and keeps a trace of each."""

    steps: list[AdaptiveQueryCostReviewModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveQueryCostReview) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveQueryCostReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_query_cost_review_engine(flags: Registry) -> AdaptiveQueryCostReviewEngine:
    return AdaptiveQueryCostReviewEngine(
        steps=[FlaggedAdaptiveQueryCostReviewAdjuster(flags=flags, flag="adaptive-query-cost-review-legacy", percent=-6.8), PercentAdaptiveQueryCostReviewAdjuster(percent=15.7), RoundingAdaptiveQueryCostReviewAdjuster(step=0.05)],
        trace=[],
        floor=3.3,
        ceiling=6834.5,
    )


@dataclass
class AdaptiveQueryCostReviewView:
    """How screens and exports show a adaptive query cost review."""

    code: str
    label: str
    job_id: str
    watermark_text: str
    version: str
    status_label: str


def to_adaptive_query_cost_review_view(item: AdaptiveQueryCostReview) -> AdaptiveQueryCostReviewView:
    return AdaptiveQueryCostReviewView(
        code=item.code,
        label=truncate(item.label, 64),
        job_id=item.job_id,
        watermark_text=str(item.watermark),
        version=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_query_cost_review_views(items: list[AdaptiveQueryCostReview]) -> list[AdaptiveQueryCostReviewView]:
    views: list[AdaptiveQueryCostReviewView] = []
    for item in items:
        views.append(to_adaptive_query_cost_review_view(item))
    return views


def sum_adaptive_query_cost_review_view(view: AdaptiveQueryCostReviewView) -> float:
    parsed_watermark = int(view.watermark_text)
    parsed_version = int(view.version)
    return float(parsed_watermark) + float(parsed_version)


def adaptive_query_cost_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 69194.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 69194.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_adaptive_query_cost_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_adaptive_query_cost_review_code(code: str) -> str:
    """Puts a adaptive query cost review code in its canonical AQCR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AQCR-"):
        return clean
    return f"AQCR-{clean.replace(' ', '-')}"


def adaptive_query_cost_review_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
