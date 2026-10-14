"""Incident reviews: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class IncidentReviewStatus(StrEnum):
    """Where a incident review is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class IncidentReview:
    """One incident review, with what the planners need to act on it."""

    code: str
    label: str
    starts_at: int
    sample_rate: float
    approved: bool
    visible: bool
    floor_value: float
    status: IncidentReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentReviewStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: IncidentReviewStatus) -> bool:
        match self.status:
            case IncidentReviewStatus.PROPOSED:
                match next_:
                    case IncidentReviewStatus.APPROVED:
                        return True
                return False
            case IncidentReviewStatus.APPROVED:
                match next_:
                    case IncidentReviewStatus.REJECTED | IncidentReviewStatus.WITHDRAWN:
                        return True
                return False
            case IncidentReviewStatus.REJECTED:
                return next_ == IncidentReviewStatus.WITHDRAWN
        return False

    def move_to(self, next_: IncidentReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_volume(self) -> float:
        return round(self.floor_value * self.sample_rate, 2)

    def copy(self) -> IncidentReview:
        return IncidentReview(
            code=self.code,
            label=self.label,
            starts_at=self.starts_at,
            sample_rate=self.sample_rate,
            approved=self.approved,
            visible=self.visible,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_incident_review(code: str, label: str) -> IncidentReview:
    """Starts a incident review in status proposed."""
    return IncidentReview(
        code=code,
        label=label,
        starts_at=0,
        sample_rate=0.0,
        approved=False,
        visible=False,
        floor_value=0.0,
        status=IncidentReviewStatus.PROPOSED,
    )


class IncidentReviewRule(Protocol):
    """A rule a incident review must pass. Check returns its problems, or none."""

    def check(self, item: IncidentReview) -> list[str]: ...


@dataclass
class IncidentReviewCodePrefixRule:
    prefix: str

    def check(self, item: IncidentReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class IncidentReviewFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: IncidentReview) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class IncidentReviewSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: IncidentReview) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IncidentReviewValidator:
    """Runs every rule of a incident review."""

    rules: list[IncidentReviewRule]

    def validate(self, item: IncidentReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: IncidentReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IncidentReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_incident_review_validator() -> IncidentReviewValidator:
    return IncidentReviewValidator(
        rules=[IncidentReviewCodePrefixRule(prefix="REF"), IncidentReviewFloorValueRangeRule(min=3.9, max=2136.2), IncidentReviewSampleRateRangeRule(min=3.1, max=277.0)],
    )


class IncidentReviewStep(Protocol):
    """One step of the incident review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IncidentReview, value: float) -> float: ...


@dataclass
class FlaggedIncidentReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: IncidentReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumIncidentReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: IncidentReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentIncidentReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: IncidentReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class IncidentReviewStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: IncidentReview, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class IncidentReviewEngine:
    """Runs the incident review steps in order and keeps a trace of each."""

    steps: list[IncidentReviewStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: IncidentReview) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[IncidentReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_incident_review_engine(flags: Registry) -> IncidentReviewEngine:
    return IncidentReviewEngine(
        steps=[FlaggedIncidentReviewAdjuster(flags=flags, flag="incident-review-primary", percent=2.5), MinimumIncidentReviewAdjuster(minimum=21.1), PercentIncidentReviewAdjuster(percent=-2.8), IncidentReviewStartsAtOffsetAdjuster(weight=0.63)],
        trace=[],
        floor=5.0,
        ceiling=66731.5,
    )


@dataclass
class IncidentReviewView:
    """How screens and exports show a incident review."""

    code: str
    label: str
    starts_at_text: str
    sample_rate: str
    approved: str
    visible: str
    floor_value_text: str
    status_label: str


def to_incident_review_view(item: IncidentReview) -> IncidentReviewView:
    return IncidentReviewView(
        code=item.code,
        label=truncate(item.label, 80),
        starts_at_text=str(item.starts_at),
        sample_rate=format(item.sample_rate, ".2f"),
        approved=f"{item.approved}",
        visible=f"{item.visible}",
        floor_value_text=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_incident_review_views(items: list[IncidentReview]) -> list[IncidentReviewView]:
    views: list[IncidentReviewView] = []
    for item in items:
        views.append(to_incident_review_view(item))
    return views


def sum_incident_review_view(view: IncidentReviewView) -> float:
    parsed_starts_at = int(view.starts_at_text)
    parsed_sample_rate = float(view.sample_rate)
    parsed_floor_value = float(view.floor_value_text)
    return float(parsed_starts_at) + parsed_sample_rate + parsed_floor_value


@dataclass
class IncidentReviewReport:
    """Totals of incident reviews by label."""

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


def build_incident_review_report(title: str, items: list[IncidentReview], clock: Clock) -> IncidentReviewReport:
    groups: dict[str, list[IncidentReview]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[IncidentReview] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return IncidentReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def incident_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.19
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_incident_review(score: float) -> str:
    """Names the band a incident review score falls in."""
    if score < 38.4:
        return "elevated"
    if score < 48.7:
        return "low"
    return "ok"


def normalize_incident_review_code(code: str) -> str:
    """Puts a incident review code in its canonical IR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("IR-"):
        return clean
    return f"IR-{clean.replace(' ', '-')}"


def incident_review_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
