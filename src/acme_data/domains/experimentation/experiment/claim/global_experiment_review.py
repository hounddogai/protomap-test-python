"""Global experiment reviews: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalExperimentReviewStatus(StrEnum):
    """Where a global experiment review is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GlobalExperimentReview:
    """A global experiment review. Its code is unique within a tenant."""

    code: str
    name: str
    cost: float
    reviewer: str
    tags: list[str]
    phone: str
    ratio: float
    created_at: int
    accuracy: float
    version: int
    summary: str
    status: GlobalExperimentReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalExperimentReviewStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalExperimentReviewStatus) -> bool:
        match self.status:
            case GlobalExperimentReviewStatus.CREATED:
                return next_ == GlobalExperimentReviewStatus.PUBLISHED
            case GlobalExperimentReviewStatus.VALIDATED:
                match next_:
                    case GlobalExperimentReviewStatus.PUBLISHED | GlobalExperimentReviewStatus.RETIRED:
                        return True
                return False
            case GlobalExperimentReviewStatus.PUBLISHED:
                return next_ == GlobalExperimentReviewStatus.RETIRED
        return False

    def move_to(self, next_: GlobalExperimentReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global experiment review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{'global experiment review'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_volume(self) -> float:
        return round(self.accuracy * float(self.created_at), 2)

    def copy(self) -> GlobalExperimentReview:
        return GlobalExperimentReview(
            code=self.code,
            name=self.name,
            cost=self.cost,
            reviewer=self.reviewer,
            tags=self.tags,
            phone=self.phone,
            ratio=self.ratio,
            created_at=self.created_at,
            accuracy=self.accuracy,
            version=self.version,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_global_experiment_review(code: str, name: str) -> GlobalExperimentReview:
    """Starts a global experiment review in status created."""
    return GlobalExperimentReview(
        code=code,
        name=name,
        cost=0.0,
        reviewer="",
        tags=[],
        phone="",
        ratio=0.0,
        created_at=0,
        accuracy=0.0,
        version=0,
        summary="",
        status=GlobalExperimentReviewStatus.CREATED,
    )


class GlobalExperimentReviewRule(Protocol):
    """A rule a global experiment review must pass. Check returns its problems, or none."""

    def check(self, item: GlobalExperimentReview) -> list[str]: ...


@dataclass
class GlobalExperimentReviewRequiredPhoneRule:
    message: str

    def check(self, item: GlobalExperimentReview) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalExperimentReviewCostRangeRule:
    min: float
    max: float

    def check(self, item: GlobalExperimentReview) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class GlobalExperimentReviewReviewerLengthRule:
    max_length: int

    def check(self, item: GlobalExperimentReview) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalExperimentReviewAllowedPhoneRule:
    allowed: list[str]

    def check(self, item: GlobalExperimentReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.phone) in self.allowed:
            return [f"phone {item.phone} is unknown"]
        return []


@dataclass
class GlobalExperimentReviewCodeLengthRule:
    max_length: int

    def check(self, item: GlobalExperimentReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalExperimentReviewValidator:
    """Runs every rule of a global experiment review."""

    rules: list[GlobalExperimentReviewRule]

    def validate(self, item: GlobalExperimentReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalExperimentReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalExperimentReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_experiment_review_validator() -> GlobalExperimentReviewValidator:
    return GlobalExperimentReviewValidator(
        rules=[GlobalExperimentReviewRequiredPhoneRule(message="global experiment review needs this field"), GlobalExperimentReviewCostRangeRule(min=7.9, max=4882.7), GlobalExperimentReviewReviewerLengthRule(max_length=64), GlobalExperimentReviewAllowedPhoneRule(allowed=["default", "legacy", "scheduled"]), GlobalExperimentReviewCodeLengthRule(max_length=1000)],
    )


class GlobalExperimentReviewStep(Protocol):
    """One step of the global experiment review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalExperimentReview, value: float) -> float: ...


@dataclass
class NameGlobalExperimentReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: GlobalExperimentReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentGlobalExperimentReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalExperimentReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapGlobalExperimentReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalExperimentReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredGlobalExperimentReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalExperimentReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlobalExperimentReviewEngine:
    """Runs the global experiment review steps in order and keeps a trace of each."""

    steps: list[GlobalExperimentReviewStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalExperimentReview) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalExperimentReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_experiment_review_engine() -> GlobalExperimentReviewEngine:
    return GlobalExperimentReviewEngine(
        steps=[NameGlobalExperimentReviewAdjuster(factors={"central": 1.14}), PercentGlobalExperimentReviewAdjuster(percent=-23.8), CapGlobalExperimentReviewAdjuster(cap=48685.0), TieredGlobalExperimentReviewAdjuster(bounds=[6837.0, 8039.0], rates=[0.8, 1.18])],
        trace=[],
        floor=2.9,
        ceiling=18162.1,
    )


@dataclass
class GlobalExperimentReviewReport:
    """Totals of global experiment reviews by name."""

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


def build_global_experiment_review_report(
    title: str,
    items: list[GlobalExperimentReview],
    clock: Clock,
) -> GlobalExperimentReviewReport:
    groups: dict[str, list[GlobalExperimentReview]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalExperimentReview] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return GlobalExperimentReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_global_experiment_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_global_experiment_review_code(code: str) -> str:
    """Puts a global experiment review code in its canonical GER- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GER-"):
        return clean
    return f"GER-{clean.replace(' ', '-')}"


def global_experiment_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
