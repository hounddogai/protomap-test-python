"""Seasonal view reviews: the record, its validation rules, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.review.lenient_measure_mapping import lenient_measure_mapping_bucket
from acme_data.domains.semantic.measure.review.tiered_measure_checkpoint import TieredMeasureCheckpoint
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalViewReviewStatus(StrEnum):
    """Where a seasonal view review is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SeasonalViewReview:
    """The record of a seasonal view review and its current status."""

    code: str
    label: str
    job_id: str
    currency: str
    drift: float
    status: SeasonalViewReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalViewReviewStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SeasonalViewReviewStatus) -> bool:
        match self.status:
            case SeasonalViewReviewStatus.IDLE:
                return next_ == SeasonalViewReviewStatus.WARMING or next_ == SeasonalViewReviewStatus.READY
            case SeasonalViewReviewStatus.WARMING:
                return next_ == SeasonalViewReviewStatus.READY
            case SeasonalViewReviewStatus.READY:
                return next_ == SeasonalViewReviewStatus.DRAINING or next_ == SeasonalViewReviewStatus.STOPPED
            case SeasonalViewReviewStatus.DRAINING:
                match next_:
                    case SeasonalViewReviewStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalViewReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal view review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return self.drift

    def copy(self) -> SeasonalViewReview:
        return SeasonalViewReview(
            code=self.code,
            label=self.label,
            job_id=self.job_id,
            currency=self.currency,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_seasonal_view_review(code: str, label: str) -> SeasonalViewReview:
    """Starts a seasonal view review in status idle."""
    return SeasonalViewReview(
        code=code,
        label=label,
        job_id="",
        currency="",
        drift=0.0,
        status=SeasonalViewReviewStatus.IDLE,
    )


class SeasonalViewReviewRule(Protocol):
    """A rule a seasonal view review must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalViewReview) -> list[str]: ...


@dataclass
class SeasonalViewReviewDriftRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalViewReview) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalViewReviewJobIdLengthRule:
    max_length: int

    def check(self, item: SeasonalViewReview) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalViewReviewCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalViewReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalViewReviewCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalViewReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalViewReviewCurrencyLengthRule:
    max_length: int

    def check(self, item: SeasonalViewReview) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalViewReviewValidator:
    """Runs every rule of a seasonal view review."""

    rules: list[SeasonalViewReviewRule]

    def validate(self, item: SeasonalViewReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalViewReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalViewReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_view_review_validator() -> SeasonalViewReviewValidator:
    return SeasonalViewReviewValidator(
        rules=[SeasonalViewReviewDriftRangeRule(min=7.6, max=2559.8), SeasonalViewReviewJobIdLengthRule(max_length=86400), SeasonalViewReviewCodeLengthRule(max_length=80), SeasonalViewReviewCodePrefixRule(prefix="X"), SeasonalViewReviewCurrencyLengthRule(max_length=86400)],
    )


class SeasonalViewReviewModifier(Protocol):
    """One step of the seasonal view review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalViewReview, value: float) -> float: ...


@dataclass
class SeasonalViewReviewDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: SeasonalViewReview, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class FlaggedSeasonalViewReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalViewReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingSeasonalViewReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalViewReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapSeasonalViewReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalViewReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredSeasonalViewReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalViewReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelSeasonalViewReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: SeasonalViewReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SeasonalViewReviewEngine:
    """Runs the seasonal view review steps in order and keeps a trace of each."""

    steps: list[SeasonalViewReviewModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SeasonalViewReview) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalViewReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_seasonal_view_review_engine(flags: Registry) -> SeasonalViewReviewEngine:
    return SeasonalViewReviewEngine(
        steps=[SeasonalViewReviewDriftOffsetAdjuster(weight=1.93), FlaggedSeasonalViewReviewAdjuster(flags=flags, flag="seasonal-view-review-pending", percent=-1.0), RoundingSeasonalViewReviewAdjuster(step=1.0), CapSeasonalViewReviewAdjuster(cap=9411.0), TieredSeasonalViewReviewAdjuster(bounds=[1655.0, 2389.0, 8938.0, 9025.0], rates=[0.87, 1.05, 1.17, 1.03]), LabelSeasonalViewReviewAdjuster(factors={"central": 1.02, "west": 0.72})],
        trace=[],
        floor=4.2,
        ceiling=55243.8,
    )


@dataclass
class SeasonalViewReviewView:
    """How screens and exports show a seasonal view review."""

    code: str
    label_text: str
    job_id_text: str
    currency: str
    drift: str
    status_label: str


def to_seasonal_view_review_view(item: SeasonalViewReview) -> SeasonalViewReviewView:
    return SeasonalViewReviewView(
        code=item.code,
        label_text=truncate(item.label, 64),
        job_id_text=item.job_id,
        currency=truncate(item.currency, 40),
        drift=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_view_review_views(items: list[SeasonalViewReview]) -> list[SeasonalViewReviewView]:
    views: list[SeasonalViewReviewView] = []
    for item in items:
        views.append(to_seasonal_view_review_view(item))
    return views


def sum_seasonal_view_review_view(view: SeasonalViewReviewView) -> float:
    parsed_drift = float(view.drift)
    return parsed_drift


@dataclass
class SeasonalViewReviewReport:
    """Totals of seasonal view reviews by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_seasonal_view_review_report(
    title: str,
    items: list[SeasonalViewReview],
    clock: Clock,
) -> SeasonalViewReviewReport:
    groups: dict[str, list[SeasonalViewReview]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalViewReview] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return SeasonalViewReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_seasonal_view_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-view-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_seasonal_view_review(score: float) -> str:
    """Names the band a seasonal view review score falls in."""
    if score < 1.1:
        return "minimal"
    if score < 4.4:
        return "ok"
    if score < 65.5:
        return "critical"
    return "medium"


def seasonal_view_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 25651.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 25651.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_tiered_measure_checkpoints_for_review(items: list[TieredMeasureCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_seasonal_view_reviews_from_checkpoint(items: list[TieredMeasureCheckpoint]) -> list[SeasonalViewReview]:
    out: list[SeasonalViewReview] = []
    for item in items:
        derived = new_seasonal_view_review(item.code + "-copy", item.label())
        out.append(derived)
    return out


def assign_seasonal_view_review(item: SeasonalViewReview) -> str:
    return lenient_measure_mapping_bucket(item.measured_value())
