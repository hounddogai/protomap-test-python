"""Primary analysis segments: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryAnalysisSegmentStatus(StrEnum):
    """Where a primary analysis segment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PrimaryAnalysisSegment:
    """The record of a primary analysis segment and its current status."""

    code: str
    title: str
    model_id: str
    currency: str
    approved: bool
    feature_name: str
    budget: float
    pinned: bool
    description: str
    status: PrimaryAnalysisSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryAnalysisSegmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PrimaryAnalysisSegmentStatus) -> bool:
        match self.status:
            case PrimaryAnalysisSegmentStatus.IDLE:
                match next_:
                    case PrimaryAnalysisSegmentStatus.WARMING | PrimaryAnalysisSegmentStatus.DRAINING:
                        return True
                return False
            case PrimaryAnalysisSegmentStatus.WARMING:
                match next_:
                    case PrimaryAnalysisSegmentStatus.STOPPED:
                        return True
                return False
            case PrimaryAnalysisSegmentStatus.READY:
                return next_ == PrimaryAnalysisSegmentStatus.DRAINING
            case PrimaryAnalysisSegmentStatus.DRAINING:
                match next_:
                    case PrimaryAnalysisSegmentStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryAnalysisSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary analysis segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'primary analysis segment'} {self.code}"

    def measured_value(self) -> float:
        return self.budget

    def copy(self) -> PrimaryAnalysisSegment:
        return PrimaryAnalysisSegment(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            currency=self.currency,
            approved=self.approved,
            feature_name=self.feature_name,
            budget=self.budget,
            pinned=self.pinned,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_analysis_segment(code: str, title: str) -> PrimaryAnalysisSegment:
    """Starts a primary analysis segment in status idle."""
    return PrimaryAnalysisSegment(
        code=code,
        title=title,
        model_id="",
        currency="",
        approved=False,
        feature_name="",
        budget=0.0,
        pinned=False,
        description="",
        status=PrimaryAnalysisSegmentStatus.IDLE,
    )


class PrimaryAnalysisSegmentRule(Protocol):
    """A rule a primary analysis segment must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryAnalysisSegment) -> list[str]: ...


@dataclass
class PrimaryAnalysisSegmentCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryAnalysisSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryAnalysisSegmentCurrencyLengthRule:
    max_length: int

    def check(self, item: PrimaryAnalysisSegment) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryAnalysisSegmentApprovedGuardRule:
    limit: float

    def check(self, item: PrimaryAnalysisSegment) -> list[str]:
        if item.approved and item.budget > self.limit:
            return [f"budget {item.budget} exceeds {self.limit} while approved"]
        return []


@dataclass
class PrimaryAnalysisSegmentModelIdLengthRule:
    max_length: int

    def check(self, item: PrimaryAnalysisSegment) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryAnalysisSegmentValidator:
    """Runs every rule of a primary analysis segment."""

    rules: list[PrimaryAnalysisSegmentRule]

    def validate(self, item: PrimaryAnalysisSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryAnalysisSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryAnalysisSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_analysis_segment_validator() -> PrimaryAnalysisSegmentValidator:
    return PrimaryAnalysisSegmentValidator(
        rules=[PrimaryAnalysisSegmentCodeLengthRule(max_length=3600), PrimaryAnalysisSegmentCurrencyLengthRule(max_length=1000), PrimaryAnalysisSegmentApprovedGuardRule(limit=8.4), PrimaryAnalysisSegmentModelIdLengthRule(max_length=120)],
    )


class PrimaryAnalysisSegmentFactor(Protocol):
    """One step of the primary analysis segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryAnalysisSegment, value: float) -> float: ...


@dataclass
class PrimaryAnalysisSegmentBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: PrimaryAnalysisSegment, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class CapPrimaryAnalysisSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryAnalysisSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentPrimaryAnalysisSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryAnalysisSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedPrimaryAnalysisSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryAnalysisSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPrimaryAnalysisSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryAnalysisSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredPrimaryAnalysisSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryAnalysisSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PrimaryAnalysisSegmentEngine:
    """Runs the primary analysis segment steps in order and keeps a trace of each."""

    steps: list[PrimaryAnalysisSegmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryAnalysisSegment) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryAnalysisSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_analysis_segment_engine(flags: Registry) -> PrimaryAnalysisSegmentEngine:
    return PrimaryAnalysisSegmentEngine(
        steps=[PrimaryAnalysisSegmentBudgetOffsetAdjuster(weight=1.08), CapPrimaryAnalysisSegmentAdjuster(cap=43674.0), PercentPrimaryAnalysisSegmentAdjuster(percent=12.7), FlaggedPrimaryAnalysisSegmentAdjuster(flags=flags, flag="primary-analysis-segment-rolling", percent=0.8), MinimumPrimaryAnalysisSegmentAdjuster(minimum=32.4), TieredPrimaryAnalysisSegmentAdjuster(bounds=[3728.0, 5825.0, 6679.0], rates=[1.04, 1.17, 1.17])],
        trace=[],
        floor=3.8,
        ceiling=11439.8,
    )


@dataclass
class PrimaryAnalysisSegmentView:
    """How screens and exports show a primary analysis segment."""

    code: str
    title: str
    model_id: str
    currency_text: str
    approved: str
    feature_name: str
    budget: str
    pinned_text: str
    description: str
    status_label: str


def to_primary_analysis_segment_view(item: PrimaryAnalysisSegment) -> PrimaryAnalysisSegmentView:
    return PrimaryAnalysisSegmentView(
        code=item.code,
        title=item.title,
        model_id=truncate(item.model_id, 120),
        currency_text=item.currency,
        approved=f"{item.approved}",
        feature_name=item.feature_name,
        budget=format(item.budget, ".2f"),
        pinned_text=f"{item.pinned}",
        description=truncate(item.description, 120),
        status_label=f"{item.status}".upper(),
    )


def to_primary_analysis_segment_views(items: list[PrimaryAnalysisSegment]) -> list[PrimaryAnalysisSegmentView]:
    views: list[PrimaryAnalysisSegmentView] = []
    for item in items:
        views.append(to_primary_analysis_segment_view(item))
    return views


def sum_primary_analysis_segment_view(view: PrimaryAnalysisSegmentView) -> float:
    parsed_budget = float(view.budget)
    return parsed_budget


@dataclass
class PrimaryAnalysisSegmentReport:
    """Totals of primary analysis segments by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_primary_analysis_segment_report(
    title: str,
    items: list[PrimaryAnalysisSegment],
    clock: Clock,
) -> PrimaryAnalysisSegmentReport:
    groups: dict[str, list[PrimaryAnalysisSegment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryAnalysisSegment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return PrimaryAnalysisSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_primary_analysis_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-analysis-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_primary_analysis_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_analysis_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.26
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def primary_analysis_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60
