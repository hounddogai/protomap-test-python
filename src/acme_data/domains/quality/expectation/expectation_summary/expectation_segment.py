"""Expectation segments: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ExpectationSegmentStatus(StrEnum):
    """Where a expectation segment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ExpectationSegment:
    """A expectation segment. Its code is unique within a tenant."""

    code: str
    label: str
    discount: float
    contact_email: str
    ends_at: int
    status: ExpectationSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationSegmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ExpectationSegmentStatus) -> bool:
        match self.status:
            case ExpectationSegmentStatus.PROPOSED:
                match next_:
                    case ExpectationSegmentStatus.APPROVED:
                        return True
                return False
            case ExpectationSegmentStatus.APPROVED:
                match next_:
                    case ExpectationSegmentStatus.REJECTED:
                        return True
                return False
            case ExpectationSegmentStatus.REJECTED:
                return next_ == ExpectationSegmentStatus.WITHDRAWN
        return False

    def move_to(self, next_: ExpectationSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_load(self) -> float:
        return round(self.discount * float(self.ends_at), 2)

    def copy(self) -> ExpectationSegment:
        return ExpectationSegment(
            code=self.code,
            label=self.label,
            discount=self.discount,
            contact_email=self.contact_email,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_expectation_segment(code: str, label: str) -> ExpectationSegment:
    """Starts a expectation segment in status proposed."""
    return ExpectationSegment(
        code=code,
        label=label,
        discount=0.0,
        contact_email="",
        ends_at=0,
        status=ExpectationSegmentStatus.PROPOSED,
    )


class ExpectationSegmentRule(Protocol):
    """A rule a expectation segment must pass. Check returns its problems, or none."""

    def check(self, item: ExpectationSegment) -> list[str]: ...


@dataclass
class ExpectationSegmentAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ExpectationSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class ExpectationSegmentCodePrefixRule:
    prefix: str

    def check(self, item: ExpectationSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExpectationSegmentDiscountRangeRule:
    min: float
    max: float

    def check(self, item: ExpectationSegment) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExpectationSegmentEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: ExpectationSegment) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExpectationSegmentValidator:
    """Runs every rule of a expectation segment."""

    rules: list[ExpectationSegmentRule]

    def validate(self, item: ExpectationSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExpectationSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExpectationSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_expectation_segment_validator() -> ExpectationSegmentValidator:
    return ExpectationSegmentValidator(
        rules=[ExpectationSegmentAllowedCodeRule(allowed=["pending"]), ExpectationSegmentCodePrefixRule(prefix="ACM"), ExpectationSegmentDiscountRangeRule(min=5.9, max=310.4), ExpectationSegmentEndsAtRangeRule(min=16, max=64)],
    )


class ExpectationSegmentModifier(Protocol):
    """One step of the expectation segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExpectationSegment, value: float) -> float: ...


@dataclass
class MinimumExpectationSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExpectationSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedExpectationSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExpectationSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapExpectationSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExpectationSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingExpectationSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExpectationSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ExpectationSegmentDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: ExpectationSegment, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class PercentExpectationSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExpectationSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExpectationSegmentEngine:
    """Runs the expectation segment steps in order and keeps a trace of each."""

    steps: list[ExpectationSegmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ExpectationSegment) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExpectationSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_expectation_segment_engine(flags: Registry) -> ExpectationSegmentEngine:
    return ExpectationSegmentEngine(
        steps=[MinimumExpectationSegmentAdjuster(minimum=43.9), FlaggedExpectationSegmentAdjuster(flags=flags, flag="expectation-segment-seasonal", percent=-7.4), CapExpectationSegmentAdjuster(cap=40651.0), RoundingExpectationSegmentAdjuster(step=0.5), ExpectationSegmentDiscountOffsetAdjuster(weight=1.51), PercentExpectationSegmentAdjuster(percent=-21.4)],
        trace=[],
        floor=3.3,
        ceiling=16316.6,
    )


@dataclass
class ExpectationSegmentView:
    """How screens and exports show a expectation segment."""

    code: str
    label: str
    discount_text: str
    contact_email: str
    ends_at: str
    status_label: str


def to_expectation_segment_view(item: ExpectationSegment) -> ExpectationSegmentView:
    return ExpectationSegmentView(
        code=item.code,
        label=item.label,
        discount_text=format(item.discount, ".2f"),
        contact_email=truncate(item.contact_email, 64),
        ends_at=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_expectation_segment_views(items: list[ExpectationSegment]) -> list[ExpectationSegmentView]:
    views: list[ExpectationSegmentView] = []
    for item in items:
        views.append(to_expectation_segment_view(item))
    return views


def sum_expectation_segment_view(view: ExpectationSegmentView) -> float:
    parsed_discount = float(view.discount_text)
    parsed_ends_at = int(view.ends_at)
    return parsed_discount + float(parsed_ends_at)


@dataclass
class ExpectationSegmentReport:
    """Totals of expectation segments by label."""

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


def build_expectation_segment_report(
    title: str,
    items: list[ExpectationSegment],
    clock: Clock,
) -> ExpectationSegmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return ExpectationSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_expectation_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("expectation-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def expectation_segment_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_expectation_segment(score: float) -> str:
    """Names the band a expectation segment score falls in."""
    if score < 26.3:
        return "critical"
    if score < 45.5:
        return "minimal"
    if score < 51.6:
        return "high"
    if score < 95.0:
        return "elevated"
    return "medium"
