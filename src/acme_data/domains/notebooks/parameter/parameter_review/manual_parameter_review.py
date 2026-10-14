"""Manual parameter reviews: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualParameterReviewStatus(StrEnum):
    """Where a manual parameter review is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualParameterReview:
    """One manual parameter review, with what the planners need to act on it."""

    code: str
    name: str
    currency: str
    version: int
    contact_email: str
    discount: float
    drift: float
    tags: list[str]
    score: float
    batch_size: int
    expires_at: int
    status: ManualParameterReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualParameterReviewStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualParameterReviewStatus) -> bool:
        match self.status:
            case ManualParameterReviewStatus.OPEN:
                match next_:
                    case ManualParameterReviewStatus.IN_REVIEW | ManualParameterReviewStatus.RESOLVED:
                        return True
                return False
            case ManualParameterReviewStatus.IN_REVIEW:
                match next_:
                    case ManualParameterReviewStatus.REOPENED | ManualParameterReviewStatus.ARCHIVED:
                        return True
                return False
            case ManualParameterReviewStatus.RESOLVED:
                match next_:
                    case ManualParameterReviewStatus.ARCHIVED:
                        return True
                return False
            case ManualParameterReviewStatus.REOPENED:
                return next_ == ManualParameterReviewStatus.ARCHIVED
        return False

    def move_to(self, next_: ManualParameterReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual parameter review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_value(self) -> float:
        return round(float(self.version) + float(self.batch_size), 2)

    def copy(self) -> ManualParameterReview:
        return ManualParameterReview(
            code=self.code,
            name=self.name,
            currency=self.currency,
            version=self.version,
            contact_email=self.contact_email,
            discount=self.discount,
            drift=self.drift,
            tags=self.tags,
            score=self.score,
            batch_size=self.batch_size,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_parameter_review(code: str, name: str) -> ManualParameterReview:
    """Starts a manual parameter review in status open."""
    return ManualParameterReview(
        code=code,
        name=name,
        currency="",
        version=0,
        contact_email="",
        discount=0.0,
        drift=0.0,
        tags=[],
        score=0.0,
        batch_size=0,
        expires_at=0,
        status=ManualParameterReviewStatus.OPEN,
    )


class ManualParameterReviewRule(Protocol):
    """A rule a manual parameter review must pass. Check returns its problems, or none."""

    def check(self, item: ManualParameterReview) -> list[str]: ...


@dataclass
class ManualParameterReviewTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: ManualParameterReview) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class ManualParameterReviewAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ManualParameterReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class ManualParameterReviewCurrencyLengthRule:
    max_length: int

    def check(self, item: ManualParameterReview) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualParameterReviewNameLengthRule:
    max_length: int

    def check(self, item: ManualParameterReview) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualParameterReviewRequiredNameRule:
    message: str

    def check(self, item: ManualParameterReview) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualParameterReviewDiscountRangeRule:
    min: float
    max: float

    def check(self, item: ManualParameterReview) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualParameterReviewValidator:
    """Runs every rule of a manual parameter review."""

    rules: list[ManualParameterReviewRule]

    def validate(self, item: ManualParameterReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualParameterReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualParameterReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_parameter_review_validator() -> ManualParameterReviewValidator:
    return ManualParameterReviewValidator(
        rules=[ManualParameterReviewTagsLimitRule(max_count=64, banned=["primary"]), ManualParameterReviewAllowedCodeRule(allowed=[]), ManualParameterReviewCurrencyLengthRule(max_length=1000), ManualParameterReviewNameLengthRule(max_length=80), ManualParameterReviewRequiredNameRule(message="manual parameter review needs this field"), ManualParameterReviewDiscountRangeRule(min=0.5, max=148.5)],
    )


class ManualParameterReviewStep(Protocol):
    """One step of the manual parameter review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualParameterReview, value: float) -> float: ...


@dataclass
class MinimumManualParameterReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualParameterReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapManualParameterReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualParameterReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedManualParameterReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualParameterReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualParameterReviewEngine:
    """Runs the manual parameter review steps in order and keeps a trace of each."""

    steps: list[ManualParameterReviewStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualParameterReview) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualParameterReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_parameter_review_engine(flags: Registry) -> ManualParameterReviewEngine:
    return ManualParameterReviewEngine(
        steps=[MinimumManualParameterReviewAdjuster(minimum=0.2), CapManualParameterReviewAdjuster(cap=13114.0), FlaggedManualParameterReviewAdjuster(flags=flags, flag="manual-parameter-review-seasonal", percent=-2.6)],
        trace=[],
        floor=1.4,
        ceiling=87776.3,
    )


@dataclass
class ManualParameterReviewReport:
    """Totals of manual parameter reviews by name."""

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


def build_manual_parameter_review_report(
    title: str,
    items: list[ManualParameterReview],
    clock: Clock,
) -> ManualParameterReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return ManualParameterReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_manual_parameter_review(score: float) -> str:
    """Names the band a manual parameter review score falls in."""
    if score < 30.5:
        return "ok"
    if score < 31.5:
        return "watch"
    return "low"


def merge_manual_parameter_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
