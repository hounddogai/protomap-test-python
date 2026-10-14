"""Masking rule reviews: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class MaskingRuleReviewStatus(StrEnum):
    """Where a masking rule review is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class MaskingRuleReview:
    """A masking rule review. Its code is unique within a tenant."""

    code: str
    title: str
    category: str
    label: str
    accuracy: float
    cost: float
    active: bool
    locale: str
    name: str
    segment: str
    created_at: int
    status: MaskingRuleReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRuleReviewStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: MaskingRuleReviewStatus) -> bool:
        match self.status:
            case MaskingRuleReviewStatus.DRAFT:
                match next_:
                    case MaskingRuleReviewStatus.PENDING:
                        return True
                return False
            case MaskingRuleReviewStatus.PENDING:
                return next_ == MaskingRuleReviewStatus.ACTIVE or next_ == MaskingRuleReviewStatus.CLOSED
            case MaskingRuleReviewStatus.ACTIVE:
                match next_:
                    case MaskingRuleReviewStatus.SUSPENDED | MaskingRuleReviewStatus.CLOSED:
                        return True
                return False
            case MaskingRuleReviewStatus.SUSPENDED:
                match next_:
                    case MaskingRuleReviewStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: MaskingRuleReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_volume(self) -> float:
        return round(float(self.created_at) + self.accuracy, 2)

    def copy(self) -> MaskingRuleReview:
        return MaskingRuleReview(
            code=self.code,
            title=self.title,
            category=self.category,
            label=self.label,
            accuracy=self.accuracy,
            cost=self.cost,
            active=self.active,
            locale=self.locale,
            name=self.name,
            segment=self.segment,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_masking_rule_review(code: str, title: str) -> MaskingRuleReview:
    """Starts a masking rule review in status draft."""
    return MaskingRuleReview(
        code=code,
        title=title,
        category="",
        label="",
        accuracy=0.0,
        cost=0.0,
        active=False,
        locale="",
        name="",
        segment="",
        created_at=0,
        status=MaskingRuleReviewStatus.DRAFT,
    )


class MaskingRuleReviewRule(Protocol):
    """A rule a masking rule review must pass. Check returns its problems, or none."""

    def check(self, item: MaskingRuleReview) -> list[str]: ...


@dataclass
class MaskingRuleReviewCodePrefixRule:
    prefix: str

    def check(self, item: MaskingRuleReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MaskingRuleReviewRequiredCodeRule:
    message: str

    def check(self, item: MaskingRuleReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleReviewActiveGuardRule:
    limit: float

    def check(self, item: MaskingRuleReview) -> list[str]:
        if item.active and item.accuracy > self.limit:
            return [f"accuracy {item.accuracy} exceeds {self.limit} while active"]
        return []


@dataclass
class MaskingRuleReviewCategoryLengthRule:
    max_length: int

    def check(self, item: MaskingRuleReview) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRuleReviewCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: MaskingRuleReview) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MaskingRuleReviewLabelLengthRule:
    max_length: int

    def check(self, item: MaskingRuleReview) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRuleReviewValidator:
    """Runs every rule of a masking rule review."""

    rules: list[MaskingRuleReviewRule]

    def validate(self, item: MaskingRuleReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MaskingRuleReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MaskingRuleReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_masking_rule_review_validator() -> MaskingRuleReviewValidator:
    return MaskingRuleReviewValidator(
        rules=[MaskingRuleReviewCodePrefixRule(prefix="X"), MaskingRuleReviewRequiredCodeRule(message="masking rule review needs a value"), MaskingRuleReviewActiveGuardRule(limit=5.5), MaskingRuleReviewCategoryLengthRule(max_length=255), MaskingRuleReviewCreatedAtRangeRule(min=64, max=120), MaskingRuleReviewLabelLengthRule(max_length=255)],
    )


class MaskingRuleReviewAdjuster(Protocol):
    """One step of the masking rule review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MaskingRuleReview, value: float) -> float: ...


@dataclass
class MinimumMaskingRuleReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MaskingRuleReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentMaskingRuleReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MaskingRuleReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapMaskingRuleReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MaskingRuleReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedMaskingRuleReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MaskingRuleReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MaskingRuleReviewAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: MaskingRuleReview, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class TieredMaskingRuleReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MaskingRuleReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MaskingRuleReviewEngine:
    """Runs the masking rule review steps in order and keeps a trace of each."""

    steps: list[MaskingRuleReviewAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: MaskingRuleReview) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MaskingRuleReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_masking_rule_review_engine(flags: Registry) -> MaskingRuleReviewEngine:
    return MaskingRuleReviewEngine(
        steps=[MinimumMaskingRuleReviewAdjuster(minimum=19.7), PercentMaskingRuleReviewAdjuster(percent=-2.0), CapMaskingRuleReviewAdjuster(cap=33610.0), FlaggedMaskingRuleReviewAdjuster(flags=flags, flag="masking-rule-review-regional", percent=-6.6), MaskingRuleReviewAccuracyOffsetAdjuster(weight=0.45), TieredMaskingRuleReviewAdjuster(bounds=[336.0, 8755.0], rates=[1.09, 0.98])],
        trace=[],
        floor=3.5,
        ceiling=94511.3,
    )


@dataclass
class MaskingRuleReviewReport:
    """Totals of masking rule reviews by category."""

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


def build_masking_rule_review_report(
    title: str,
    items: list[MaskingRuleReview],
    clock: Clock,
) -> MaskingRuleReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return MaskingRuleReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def masking_rule_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.63
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_masking_rule_review_code(code: str) -> str:
    """Puts a masking rule review code in its canonical MRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MRR-"):
        return clean
    return f"MRR-{clean.replace(' ', '-')}"
