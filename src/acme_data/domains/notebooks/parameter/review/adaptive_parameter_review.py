"""Adaptive parameter reviews: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveParameterReviewStatus(StrEnum):
    """Where a adaptive parameter review is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AdaptiveParameterReview:
    """A adaptive parameter review as the parameter team keeps it."""

    code: str
    title: str
    sequence: int
    schema_version: int
    category: str
    visible: bool
    pinned: bool
    freshness_hours: int
    summary: str
    status: AdaptiveParameterReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveParameterReviewStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveParameterReviewStatus) -> bool:
        match self.status:
            case AdaptiveParameterReviewStatus.IDLE:
                match next_:
                    case AdaptiveParameterReviewStatus.STOPPED:
                        return True
                return False
            case AdaptiveParameterReviewStatus.WARMING:
                match next_:
                    case AdaptiveParameterReviewStatus.STOPPED:
                        return True
                return False
            case AdaptiveParameterReviewStatus.READY:
                return next_ == AdaptiveParameterReviewStatus.DRAINING
            case AdaptiveParameterReviewStatus.DRAINING:
                match next_:
                    case AdaptiveParameterReviewStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveParameterReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive parameter review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'adaptive parameter review'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.schema_version) * float(self.sequence), 2)

    def copy(self) -> AdaptiveParameterReview:
        return AdaptiveParameterReview(
            code=self.code,
            title=self.title,
            sequence=self.sequence,
            schema_version=self.schema_version,
            category=self.category,
            visible=self.visible,
            pinned=self.pinned,
            freshness_hours=self.freshness_hours,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_adaptive_parameter_review(code: str, title: str) -> AdaptiveParameterReview:
    """Starts a adaptive parameter review in status idle."""
    return AdaptiveParameterReview(
        code=code,
        title=title,
        sequence=0,
        schema_version=0,
        category="",
        visible=False,
        pinned=False,
        freshness_hours=0,
        summary="",
        status=AdaptiveParameterReviewStatus.IDLE,
    )


class AdaptiveParameterReviewRule(Protocol):
    """A rule a adaptive parameter review must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveParameterReview) -> list[str]: ...


@dataclass
class AdaptiveParameterReviewTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveParameterReview) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveParameterReviewFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveParameterReview) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveParameterReviewRequiredCategoryRule:
    message: str

    def check(self, item: AdaptiveParameterReview) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveParameterReviewRequiredSummaryRule:
    message: str

    def check(self, item: AdaptiveParameterReview) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveParameterReviewCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveParameterReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveParameterReviewValidator:
    """Runs every rule of a adaptive parameter review."""

    rules: list[AdaptiveParameterReviewRule]

    def validate(self, item: AdaptiveParameterReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveParameterReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveParameterReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_parameter_review_validator() -> AdaptiveParameterReviewValidator:
    return AdaptiveParameterReviewValidator(
        rules=[AdaptiveParameterReviewTitleLengthRule(max_length=16), AdaptiveParameterReviewFreshnessHoursRangeRule(min=120, max=120), AdaptiveParameterReviewRequiredCategoryRule(message="adaptive parameter review needs a value"), AdaptiveParameterReviewRequiredSummaryRule(message="adaptive parameter review needs this field"), AdaptiveParameterReviewCodePrefixRule(prefix="ACM")],
    )


class AdaptiveParameterReviewAdjuster(Protocol):
    """One step of the adaptive parameter review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveParameterReview, value: float) -> float: ...


@dataclass
class CategoryAdaptiveParameterReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: AdaptiveParameterReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredAdaptiveParameterReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveParameterReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumAdaptiveParameterReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveParameterReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentAdaptiveParameterReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveParameterReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapAdaptiveParameterReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveParameterReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AdaptiveParameterReviewEngine:
    """Runs the adaptive parameter review steps in order and keeps a trace of each."""

    steps: list[AdaptiveParameterReviewAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveParameterReview) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveParameterReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_parameter_review_engine() -> AdaptiveParameterReviewEngine:
    return AdaptiveParameterReviewEngine(
        steps=[CategoryAdaptiveParameterReviewAdjuster(factors={"online": 1.21}), TieredAdaptiveParameterReviewAdjuster(bounds=[1279.0, 1414.0, 7669.0, 7713.0], rates=[1.15, 0.86, 0.89, 1.07]), MinimumAdaptiveParameterReviewAdjuster(minimum=6.5), PercentAdaptiveParameterReviewAdjuster(percent=1.0), CapAdaptiveParameterReviewAdjuster(cap=33857.0)],
        trace=[],
        floor=1.7,
        ceiling=88887.8,
    )


@dataclass
class AdaptiveParameterReviewView:
    """How screens and exports show a adaptive parameter review."""

    code: str
    title: str
    sequence: str
    schema_version_text: str
    category: str
    visible_text: str
    pinned: str
    freshness_hours: str
    summary: str
    status_label: str


def to_adaptive_parameter_review_view(item: AdaptiveParameterReview) -> AdaptiveParameterReviewView:
    return AdaptiveParameterReviewView(
        code=item.code,
        title=item.title,
        sequence=str(item.sequence),
        schema_version_text=str(item.schema_version),
        category=item.category,
        visible_text=f"{item.visible}",
        pinned=f"{item.pinned}",
        freshness_hours=str(item.freshness_hours),
        summary=truncate(item.summary, 120),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_parameter_review_views(items: list[AdaptiveParameterReview]) -> list[AdaptiveParameterReviewView]:
    views: list[AdaptiveParameterReviewView] = []
    for item in items:
        views.append(to_adaptive_parameter_review_view(item))
    return views


def sum_adaptive_parameter_review_view(view: AdaptiveParameterReviewView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_schema_version = int(view.schema_version_text)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_sequence) + float(parsed_schema_version) + float(parsed_freshness_hours)


@dataclass
class AdaptiveParameterReviewReport:
    """Totals of adaptive parameter reviews by category."""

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


def build_adaptive_parameter_review_report(
    title: str,
    items: list[AdaptiveParameterReview],
    clock: Clock,
) -> AdaptiveParameterReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveParameterReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_adaptive_parameter_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-parameter-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_adaptive_parameter_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_adaptive_parameter_review_code(code: str) -> str:
    """Puts a adaptive parameter review code in its canonical APR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("APR-"):
        return clean
    return f"APR-{clean.replace(' ', '-')}"


def adaptive_parameter_review_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
