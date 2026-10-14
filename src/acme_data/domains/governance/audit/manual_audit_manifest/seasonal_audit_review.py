"""Seasonal audit reviews: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class SeasonalAuditReviewStatus(StrEnum):
    """Where a seasonal audit review is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalAuditReview:
    """One seasonal audit review, with what the planners need to act on it."""

    code: str
    label: str
    archived: bool
    freshness_hours: int
    weight: float
    grace_days: int
    dataset_id: str
    status: SeasonalAuditReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalAuditReviewStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalAuditReviewStatus) -> bool:
        match self.status:
            case SeasonalAuditReviewStatus.PROPOSED:
                match next_:
                    case SeasonalAuditReviewStatus.APPROVED:
                        return True
                return False
            case SeasonalAuditReviewStatus.APPROVED:
                match next_:
                    case SeasonalAuditReviewStatus.REJECTED | SeasonalAuditReviewStatus.WITHDRAWN:
                        return True
                return False
            case SeasonalAuditReviewStatus.REJECTED:
                match next_:
                    case SeasonalAuditReviewStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalAuditReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal audit review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'seasonal audit review'} {self.code}"

    def weighted_volume(self) -> float:
        return round(self.weight - float(self.freshness_hours), 2)

    def copy(self) -> SeasonalAuditReview:
        return SeasonalAuditReview(
            code=self.code,
            label=self.label,
            archived=self.archived,
            freshness_hours=self.freshness_hours,
            weight=self.weight,
            grace_days=self.grace_days,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_seasonal_audit_review(code: str, label: str) -> SeasonalAuditReview:
    """Starts a seasonal audit review in status proposed."""
    return SeasonalAuditReview(
        code=code,
        label=label,
        archived=False,
        freshness_hours=0,
        weight=0.0,
        grace_days=0,
        dataset_id="",
        status=SeasonalAuditReviewStatus.PROPOSED,
    )


class SeasonalAuditReviewRule(Protocol):
    """A rule a seasonal audit review must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalAuditReview) -> list[str]: ...


@dataclass
class SeasonalAuditReviewLabelLengthRule:
    max_length: int

    def check(self, item: SeasonalAuditReview) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalAuditReviewRequiredLabelRule:
    message: str

    def check(self, item: SeasonalAuditReview) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalAuditReviewCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalAuditReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalAuditReviewWeightRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalAuditReview) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalAuditReviewValidator:
    """Runs every rule of a seasonal audit review."""

    rules: list[SeasonalAuditReviewRule]

    def validate(self, item: SeasonalAuditReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalAuditReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalAuditReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_audit_review_validator() -> SeasonalAuditReviewValidator:
    return SeasonalAuditReviewValidator(
        rules=[SeasonalAuditReviewLabelLengthRule(max_length=32), SeasonalAuditReviewRequiredLabelRule(message="seasonal audit review needs a value"), SeasonalAuditReviewCodePrefixRule(prefix="X"), SeasonalAuditReviewWeightRangeRule(min=3.5, max=4429.8)],
    )


class SeasonalAuditReviewFactor(Protocol):
    """One step of the seasonal audit review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalAuditReview, value: float) -> float: ...


@dataclass
class FlaggedSeasonalAuditReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalAuditReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentSeasonalAuditReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalAuditReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalAuditReviewWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: SeasonalAuditReview, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class SeasonalAuditReviewEngine:
    """Runs the seasonal audit review steps in order and keeps a trace of each."""

    steps: list[SeasonalAuditReviewFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalAuditReview) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalAuditReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_audit_review_engine(flags: Registry) -> SeasonalAuditReviewEngine:
    return SeasonalAuditReviewEngine(
        steps=[FlaggedSeasonalAuditReviewAdjuster(flags=flags, flag="seasonal-audit-review-tiered", percent=2.6), PercentSeasonalAuditReviewAdjuster(percent=9.2), SeasonalAuditReviewWeightOffsetAdjuster(weight=1.97)],
        trace=[],
        floor=1.7,
        ceiling=61352.9,
    )


@dataclass
class SeasonalAuditReviewView:
    """How screens and exports show a seasonal audit review."""

    code_text: str
    label: str
    archived_text: str
    freshness_hours: str
    weight: str
    grace_days: str
    dataset_id_text: str
    status_label: str


def to_seasonal_audit_review_view(item: SeasonalAuditReview) -> SeasonalAuditReviewView:
    return SeasonalAuditReviewView(
        code_text=item.code,
        label=truncate(item.label, 64),
        archived_text=f"{item.archived}",
        freshness_hours=str(item.freshness_hours),
        weight=format(item.weight, ".2f"),
        grace_days=str(item.grace_days),
        dataset_id_text=truncate(item.dataset_id, 80),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_audit_review_views(items: list[SeasonalAuditReview]) -> list[SeasonalAuditReviewView]:
    views: list[SeasonalAuditReviewView] = []
    for item in items:
        views.append(to_seasonal_audit_review_view(item))
    return views


def sum_seasonal_audit_review_view(view: SeasonalAuditReviewView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_weight = float(view.weight)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_freshness_hours) + parsed_weight + float(parsed_grace_days)


def normalize_seasonal_audit_review_code(code: str) -> str:
    """Puts a seasonal audit review code in its canonical SAR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SAR-"):
        return clean
    return f"SAR-{clean.replace(' ', '-')}"


def seasonal_audit_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
