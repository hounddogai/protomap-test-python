"""Incident segments: the record, its validation rules, calculation, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.audit.incident_mapping import classify_incident_mapping
from acme_data.domains.quality.incident.audit.strict_incident_audit import StrictIncidentAudit
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class IncidentSegmentStatus(StrEnum):
    """Where a incident segment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class IncidentSegment:
    """The record of a incident segment and its current status."""

    code: str
    name: str
    ends_at: int
    version: int
    duration_minutes: int
    visible: bool
    timezone: str
    summary: str
    rate: float
    row_count: int
    status: IncidentSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentSegmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: IncidentSegmentStatus) -> bool:
        match self.status:
            case IncidentSegmentStatus.CREATED:
                match next_:
                    case IncidentSegmentStatus.VALIDATED | IncidentSegmentStatus.PUBLISHED:
                        return True
                return False
            case IncidentSegmentStatus.VALIDATED:
                match next_:
                    case IncidentSegmentStatus.RETIRED:
                        return True
                return False
            case IncidentSegmentStatus.PUBLISHED:
                return next_ == IncidentSegmentStatus.RETIRED
        return False

    def move_to(self, next_: IncidentSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_load(self) -> float:
        return round(float(self.ends_at) + float(self.version), 2)

    def copy(self) -> IncidentSegment:
        return IncidentSegment(
            code=self.code,
            name=self.name,
            ends_at=self.ends_at,
            version=self.version,
            duration_minutes=self.duration_minutes,
            visible=self.visible,
            timezone=self.timezone,
            summary=self.summary,
            rate=self.rate,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_incident_segment(code: str, name: str) -> IncidentSegment:
    """Starts a incident segment in status created."""
    return IncidentSegment(
        code=code,
        name=name,
        ends_at=0,
        version=0,
        duration_minutes=0,
        visible=False,
        timezone="",
        summary="",
        rate=0.0,
        row_count=0,
        status=IncidentSegmentStatus.CREATED,
    )


class IncidentSegmentRule(Protocol):
    """A rule a incident segment must pass. Check returns its problems, or none."""

    def check(self, item: IncidentSegment) -> list[str]: ...


@dataclass
class IncidentSegmentNameLengthRule:
    max_length: int

    def check(self, item: IncidentSegment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentSegmentTimezoneLengthRule:
    max_length: int

    def check(self, item: IncidentSegment) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentSegmentAllowedNameRule:
    allowed: list[str]

    def check(self, item: IncidentSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is below minimum"]
        return []


@dataclass
class IncidentSegmentRequiredSummaryRule:
    message: str

    def check(self, item: IncidentSegment) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentSegmentRequiredTimezoneRule:
    message: str

    def check(self, item: IncidentSegment) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentSegmentValidator:
    """Runs every rule of a incident segment."""

    rules: list[IncidentSegmentRule]

    def validate(self, item: IncidentSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: IncidentSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IncidentSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_incident_segment_validator() -> IncidentSegmentValidator:
    return IncidentSegmentValidator(
        rules=[IncidentSegmentNameLengthRule(max_length=80), IncidentSegmentTimezoneLengthRule(max_length=80), IncidentSegmentAllowedNameRule(allowed=["batched"]), IncidentSegmentRequiredSummaryRule(message="incident segment needs a value"), IncidentSegmentRequiredTimezoneRule(message="incident segment needs this field")],
    )


class IncidentSegmentAdjuster(Protocol):
    """One step of the incident segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IncidentSegment, value: float) -> float: ...


@dataclass
class CapIncidentSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: IncidentSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredIncidentSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: IncidentSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumIncidentSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: IncidentSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class IncidentSegmentEngine:
    """Runs the incident segment steps in order and keeps a trace of each."""

    steps: list[IncidentSegmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: IncidentSegment) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IncidentSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_incident_segment_engine() -> IncidentSegmentEngine:
    return IncidentSegmentEngine(
        steps=[CapIncidentSegmentAdjuster(cap=10179.0), TieredIncidentSegmentAdjuster(bounds=[371.0, 3946.0], rates=[1.04, 1.2]), MinimumIncidentSegmentAdjuster(minimum=49.0)],
        trace=[],
        floor=1.3,
        ceiling=46868.5,
    )


@dataclass
class IncidentSegmentView:
    """How screens and exports show a incident segment."""

    code: str
    name: str
    ends_at_text: str
    version: str
    duration_minutes: str
    visible: str
    timezone: str
    summary: str
    rate: str
    row_count: str
    status_label: str


def to_incident_segment_view(item: IncidentSegment) -> IncidentSegmentView:
    return IncidentSegmentView(
        code=item.code,
        name=item.name,
        ends_at_text=str(item.ends_at),
        version=str(item.version),
        duration_minutes=str(item.duration_minutes),
        visible=f"{item.visible}",
        timezone=item.timezone,
        summary=item.summary,
        rate=format(item.rate, ".2f"),
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_incident_segment_views(items: list[IncidentSegment]) -> list[IncidentSegmentView]:
    views: list[IncidentSegmentView] = []
    for item in items:
        views.append(to_incident_segment_view(item))
    return views


def sum_incident_segment_view(view: IncidentSegmentView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    parsed_version = int(view.version)
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_ends_at) + float(parsed_version) + float(parsed_duration_minutes)


@dataclass
class IncidentSegmentReport:
    """Totals of incident segments by name."""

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


def build_incident_segment_report(title: str, items: list[IncidentSegment], clock: Clock) -> IncidentSegmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return IncidentSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_incident_segment_code(code: str) -> str:
    """Puts a incident segment code in its canonical IS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("IS-"):
        return clean
    return f"IS-{clean.replace(' ', '-')}"


def classify_incident_segment(score: float) -> str:
    """Names the band a incident segment score falls in."""
    if score < 54.9:
        return "medium"
    if score < 83.8:
        return "high"
    return "watch"


def incident_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.55
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def incident_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 41030.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 41030.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_strict_incident_audits_for_segment(items: list[StrictIncidentAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_incident_segments_from_audit(items: list[StrictIncidentAudit]) -> list[IncidentSegment]:
    out: list[IncidentSegment] = []
    for item in items:
        derived = new_incident_segment(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def assign_incident_segment(item: IncidentSegment) -> str:
    return classify_incident_mapping(item.weighted_load())
