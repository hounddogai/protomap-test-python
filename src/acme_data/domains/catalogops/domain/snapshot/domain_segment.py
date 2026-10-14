"""Domain segments: the record, its validation rules, calculation, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.group.domain_proposal import DomainProposal
from acme_data.domains.catalogops.domain.group.seasonal_domain_batch import classify_seasonal_domain_batch
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DomainSegmentStatus(StrEnum):
    """Where a domain segment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DomainSegment:
    """The record of a domain segment and its current status."""

    code: str
    title: str
    drift: float
    window_days: int
    accuracy: float
    visible: bool
    status: DomainSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainSegmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DomainSegmentStatus) -> bool:
        match self.status:
            case DomainSegmentStatus.IDLE:
                return next_ == DomainSegmentStatus.WARMING
            case DomainSegmentStatus.WARMING:
                return next_ == DomainSegmentStatus.READY or next_ == DomainSegmentStatus.DRAINING
            case DomainSegmentStatus.READY:
                return next_ == DomainSegmentStatus.DRAINING or next_ == DomainSegmentStatus.STOPPED
            case DomainSegmentStatus.DRAINING:
                return next_ == DomainSegmentStatus.STOPPED
        return False

    def move_to(self, next_: DomainSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_load(self) -> float:
        return round(self.accuracy - self.drift, 2)

    def copy(self) -> DomainSegment:
        return DomainSegment(
            code=self.code,
            title=self.title,
            drift=self.drift,
            window_days=self.window_days,
            accuracy=self.accuracy,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_domain_segment(code: str, title: str) -> DomainSegment:
    """Starts a domain segment in status idle."""
    return DomainSegment(
        code=code,
        title=title,
        drift=0.0,
        window_days=0,
        accuracy=0.0,
        visible=False,
        status=DomainSegmentStatus.IDLE,
    )


class DomainSegmentRule(Protocol):
    """A rule a domain segment must pass. Check returns its problems, or none."""

    def check(self, item: DomainSegment) -> list[str]: ...


@dataclass
class DomainSegmentCodePrefixRule:
    prefix: str

    def check(self, item: DomainSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DomainSegmentVisibleGuardRule:
    limit: float

    def check(self, item: DomainSegment) -> list[str]:
        if item.visible and item.drift > self.limit:
            return [f"drift {item.drift} exceeds {self.limit} while visible"]
        return []


@dataclass
class DomainSegmentRequiredCodeRule:
    message: str

    def check(self, item: DomainSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainSegmentAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: DomainSegment) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class DomainSegmentAllowedTitleRule:
    allowed: list[str]

    def check(self, item: DomainSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is inconsistent"]
        return []


@dataclass
class DomainSegmentDriftRangeRule:
    min: float
    max: float

    def check(self, item: DomainSegment) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DomainSegmentValidator:
    """Runs every rule of a domain segment."""

    rules: list[DomainSegmentRule]

    def validate(self, item: DomainSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DomainSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_segment_validator() -> DomainSegmentValidator:
    return DomainSegmentValidator(
        rules=[DomainSegmentCodePrefixRule(prefix="Q"), DomainSegmentVisibleGuardRule(limit=7.4), DomainSegmentRequiredCodeRule(message="domain segment needs this field"), DomainSegmentAccuracyRangeRule(min=6.4, max=1679.9), DomainSegmentAllowedTitleRule(allowed=["adaptive"]), DomainSegmentDriftRangeRule(min=8.9, max=1054.7)],
    )


class DomainSegmentModifier(Protocol):
    """One step of the domain segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DomainSegment, value: float) -> float: ...


@dataclass
class TitleDomainSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: DomainSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapDomainSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DomainSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedDomainSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DomainSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumDomainSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DomainSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DomainSegmentEngine:
    """Runs the domain segment steps in order and keeps a trace of each."""

    steps: list[DomainSegmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DomainSegment) -> float:
        current = item.weighted_load()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DomainSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_domain_segment_engine(flags: Registry) -> DomainSegmentEngine:
    return DomainSegmentEngine(
        steps=[TitleDomainSegmentAdjuster(factors={"east": 0.85}), CapDomainSegmentAdjuster(cap=35597.0), FlaggedDomainSegmentAdjuster(flags=flags, flag="domain-segment-manual", percent=-6.9), MinimumDomainSegmentAdjuster(minimum=12.2)],
        trace=[],
        floor=2.2,
        ceiling=42223.3,
    )


@dataclass
class DomainSegmentView:
    """How screens and exports show a domain segment."""

    code_text: str
    title: str
    drift: str
    window_days: str
    accuracy: str
    visible: str
    status_label: str


def to_domain_segment_view(item: DomainSegment) -> DomainSegmentView:
    return DomainSegmentView(
        code_text=item.code,
        title=item.title,
        drift=format(item.drift, ".2f"),
        window_days=str(item.window_days),
        accuracy=format(item.accuracy, ".2f"),
        visible=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_domain_segment_views(items: list[DomainSegment]) -> list[DomainSegmentView]:
    views: list[DomainSegmentView] = []
    for item in items:
        views.append(to_domain_segment_view(item))
    return views


def sum_domain_segment_view(view: DomainSegmentView) -> float:
    parsed_drift = float(view.drift)
    parsed_window_days = int(view.window_days)
    parsed_accuracy = float(view.accuracy)
    return parsed_drift + float(parsed_window_days) + parsed_accuracy


@dataclass
class DomainSegmentReport:
    """Totals of domain segments by title."""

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


def build_domain_segment_report(title: str, items: list[DomainSegment], clock: Clock) -> DomainSegmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return DomainSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def domain_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 39861.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 39861.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_domain_segment_code(code: str) -> str:
    """Puts a domain segment code in its canonical DS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DS-"):
        return clean
    return f"DS-{clean.replace(' ', '-')}"


def domain_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def summarize_domain_proposals_for_segment(items: list[DomainProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_domain_segments_from_proposal(items: list[DomainProposal]) -> list[DomainSegment]:
    out: list[DomainSegment] = []
    for item in items:
        derived = new_domain_segment(item.code + "-plan", item.label())
        out.append(derived)
    return out


def match_domain_segment(item: DomainSegment) -> str:
    return classify_seasonal_domain_batch(item.weighted_load())
