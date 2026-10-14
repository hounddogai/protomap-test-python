"""Measure drafts: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MeasureDraftStatus(StrEnum):
    """Where a measure draft is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class MeasureDraft:
    """A measure draft as the measure team keeps it."""

    code: str
    name: str
    category: str
    job_id: str
    country: str
    expires_at: int
    timezone: str
    status: MeasureDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureDraftStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: MeasureDraftStatus) -> bool:
        match self.status:
            case MeasureDraftStatus.OPEN:
                match next_:
                    case MeasureDraftStatus.REOPENED:
                        return True
                return False
            case MeasureDraftStatus.IN_REVIEW:
                return next_ == MeasureDraftStatus.REOPENED or next_ == MeasureDraftStatus.ARCHIVED
            case MeasureDraftStatus.RESOLVED:
                return next_ == MeasureDraftStatus.ARCHIVED
            case MeasureDraftStatus.REOPENED:
                return next_ == MeasureDraftStatus.ARCHIVED
        return False

    def move_to(self, next_: MeasureDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return float(self.expires_at)

    def copy(self) -> MeasureDraft:
        return MeasureDraft(
            code=self.code,
            name=self.name,
            category=self.category,
            job_id=self.job_id,
            country=self.country,
            expires_at=self.expires_at,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_measure_draft(code: str, name: str) -> MeasureDraft:
    """Starts a measure draft in status open."""
    return MeasureDraft(
        code=code,
        name=name,
        category="",
        job_id="",
        country="",
        expires_at=0,
        timezone="",
        status=MeasureDraftStatus.OPEN,
    )


class MeasureDraftRule(Protocol):
    """A rule a measure draft must pass. Check returns its problems, or none."""

    def check(self, item: MeasureDraft) -> list[str]: ...


@dataclass
class MeasureDraftCodePrefixRule:
    prefix: str

    def check(self, item: MeasureDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MeasureDraftCodeLengthRule:
    max_length: int

    def check(self, item: MeasureDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureDraftAllowedCodeRule:
    allowed: list[str]

    def check(self, item: MeasureDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class MeasureDraftValidator:
    """Runs every rule of a measure draft."""

    rules: list[MeasureDraftRule]

    def validate(self, item: MeasureDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MeasureDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_draft_validator() -> MeasureDraftValidator:
    return MeasureDraftValidator(
        rules=[MeasureDraftCodePrefixRule(prefix="X"), MeasureDraftCodeLengthRule(max_length=120), MeasureDraftAllowedCodeRule(allowed=["seasonal", "lenient"])],
    )


class MeasureDraftStep(Protocol):
    """One step of the measure draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MeasureDraft, value: float) -> float: ...


@dataclass
class FlaggedMeasureDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MeasureDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MeasureDraftExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: MeasureDraft, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class MinimumMeasureDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MeasureDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentMeasureDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MeasureDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingMeasureDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MeasureDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapMeasureDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MeasureDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MeasureDraftEngine:
    """Runs the measure draft steps in order and keeps a trace of each."""

    steps: list[MeasureDraftStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: MeasureDraft) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MeasureDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_measure_draft_engine(flags: Registry) -> MeasureDraftEngine:
    return MeasureDraftEngine(
        steps=[FlaggedMeasureDraftAdjuster(flags=flags, flag="measure-draft-default", percent=9.0), MeasureDraftExpiresAtOffsetAdjuster(weight=1.44), MinimumMeasureDraftAdjuster(minimum=46.0), PercentMeasureDraftAdjuster(percent=15.5), RoundingMeasureDraftAdjuster(step=0.25), CapMeasureDraftAdjuster(cap=28226.0)],
        trace=[],
        floor=0.6,
        ceiling=58623.6,
    )


@dataclass
class MeasureDraftView:
    """How screens and exports show a measure draft."""

    code: str
    name: str
    category: str
    job_id_text: str
    country: str
    expires_at: str
    timezone_text: str
    status_label: str


def to_measure_draft_view(item: MeasureDraft) -> MeasureDraftView:
    return MeasureDraftView(
        code=item.code,
        name=truncate(item.name, 64),
        category=item.category,
        job_id_text=item.job_id,
        country=item.country,
        expires_at=str(item.expires_at),
        timezone_text=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_measure_draft_views(items: list[MeasureDraft]) -> list[MeasureDraftView]:
    views: list[MeasureDraftView] = []
    for item in items:
        views.append(to_measure_draft_view(item))
    return views


def sum_measure_draft_view(view: MeasureDraftView) -> float:
    parsed_expires_at = int(view.expires_at)
    return float(parsed_expires_at)


@dataclass
class MeasureDraftReport:
    """Totals of measure drafts by category."""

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


def build_measure_draft_report(title: str, items: list[MeasureDraft], clock: Clock) -> MeasureDraftReport:
    groups: dict[str, list[MeasureDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[MeasureDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return MeasureDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_measure_draft_code(code: str) -> str:
    """Puts a measure draft code in its canonical MD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MD-"):
        return clean
    return f"MD-{clean.replace(' ', '-')}"


def classify_measure_draft(score: float) -> str:
    """Names the band a measure draft score falls in."""
    if score < 30.4:
        return "elevated"
    if score < 46.5:
        return "low"
    if score < 84.6:
        return "ok"
    return "critical"
