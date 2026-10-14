"""Scheduled rule set segments: the record, its validation rules, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.snapshot.pending_incident_metric import (
    PendingIncidentMetric,
    pending_incident_metric_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledRuleSetSegmentStatus(StrEnum):
    """Where a scheduled rule set segment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduledRuleSetSegment:
    """A scheduled rule set segment as the rule set team keeps it."""

    code: str
    label: str
    sequence: int
    name: str
    visible: bool
    version: int
    summary: str
    contact_email: str
    ratio: float
    bytes_scanned: int
    locale: str
    status: ScheduledRuleSetSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledRuleSetSegmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduledRuleSetSegmentStatus) -> bool:
        match self.status:
            case ScheduledRuleSetSegmentStatus.NEW:
                return next_ == ScheduledRuleSetSegmentStatus.RUNNING or next_ == ScheduledRuleSetSegmentStatus.DONE
            case ScheduledRuleSetSegmentStatus.QUEUED:
                return next_ == ScheduledRuleSetSegmentStatus.RUNNING
            case ScheduledRuleSetSegmentStatus.RUNNING:
                return next_ == ScheduledRuleSetSegmentStatus.DONE
            case ScheduledRuleSetSegmentStatus.DONE:
                match next_:
                    case ScheduledRuleSetSegmentStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledRuleSetSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled rule set segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_load(self) -> float:
        return round(self.ratio + float(self.bytes_scanned), 2)

    def copy(self) -> ScheduledRuleSetSegment:
        return ScheduledRuleSetSegment(
            code=self.code,
            label=self.label,
            sequence=self.sequence,
            name=self.name,
            visible=self.visible,
            version=self.version,
            summary=self.summary,
            contact_email=self.contact_email,
            ratio=self.ratio,
            bytes_scanned=self.bytes_scanned,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_scheduled_rule_set_segment(code: str, label: str) -> ScheduledRuleSetSegment:
    """Starts a scheduled rule set segment in status new."""
    return ScheduledRuleSetSegment(
        code=code,
        label=label,
        sequence=0,
        name="",
        visible=False,
        version=0,
        summary="",
        contact_email="",
        ratio=0.0,
        bytes_scanned=0,
        locale="",
        status=ScheduledRuleSetSegmentStatus.NEW,
    )


class ScheduledRuleSetSegmentRule(Protocol):
    """A rule a scheduled rule set segment must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledRuleSetSegment) -> list[str]: ...


@dataclass
class ScheduledRuleSetSegmentSequenceRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledRuleSetSegment) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class ScheduledRuleSetSegmentVersionRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledRuleSetSegment) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledRuleSetSegmentBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledRuleSetSegment) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledRuleSetSegmentValidator:
    """Runs every rule of a scheduled rule set segment."""

    rules: list[ScheduledRuleSetSegmentRule]

    def validate(self, item: ScheduledRuleSetSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledRuleSetSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledRuleSetSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_rule_set_segment_validator() -> ScheduledRuleSetSegmentValidator:
    return ScheduledRuleSetSegmentValidator(
        rules=[ScheduledRuleSetSegmentSequenceRangeRule(min=64, max=80), ScheduledRuleSetSegmentVersionRangeRule(min=16, max=3600), ScheduledRuleSetSegmentBytesScannedRangeRule(min=1000, max=3600)],
    )


class ScheduledRuleSetSegmentFactor(Protocol):
    """One step of the scheduled rule set segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledRuleSetSegment, value: float) -> float: ...


@dataclass
class CapScheduledRuleSetSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledRuleSetSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LocaleScheduledRuleSetSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: ScheduledRuleSetSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentScheduledRuleSetSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledRuleSetSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledRuleSetSegmentEngine:
    """Runs the scheduled rule set segment steps in order and keeps a trace of each."""

    steps: list[ScheduledRuleSetSegmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledRuleSetSegment) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledRuleSetSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_rule_set_segment_engine() -> ScheduledRuleSetSegmentEngine:
    return ScheduledRuleSetSegmentEngine(
        steps=[CapScheduledRuleSetSegmentAdjuster(cap=25742.0), LocaleScheduledRuleSetSegmentAdjuster(factors={"retail": 0.94, "online": 0.87}), PercentScheduledRuleSetSegmentAdjuster(percent=19.6)],
        trace=[],
        floor=1.9,
        ceiling=1950.1,
    )


@dataclass
class ScheduledRuleSetSegmentReport:
    """Totals of scheduled rule set segments by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_scheduled_rule_set_segment_report(
    title: str,
    items: list[ScheduledRuleSetSegment],
    clock: Clock,
) -> ScheduledRuleSetSegmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledRuleSetSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_scheduled_rule_set_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_rule_set_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 99440.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 99440.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_scheduled_rule_set_segment_code(code: str) -> str:
    """Puts a scheduled rule set segment code in its canonical SRSS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SRSS-"):
        return clean
    return f"SRSS-{clean.replace(' ', '-')}"


def probe_scheduled_rule_set_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-rule-set-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_pending_incident_metrics_for_segment(items: list[PendingIncidentMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_scheduled_rule_set_segments_from_metric(
    items: list[PendingIncidentMetric],
) -> list[ScheduledRuleSetSegment]:
    out: list[ScheduledRuleSetSegment] = []
    for item in items:
        derived = new_scheduled_rule_set_segment(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def derive_scheduled_rule_set_segment(item: ScheduledRuleSetSegment) -> float:
    return pending_incident_metric_weight(5, True)
