"""Scheduled cursor thresholds: the record, its validation rules, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.proposal.scheduled_cursor_milestone import (
    ScheduledCursorMilestone,
    normalize_scheduled_cursor_milestone_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledCursorThresholdStatus(StrEnum):
    """Where a scheduled cursor threshold is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledCursorThreshold:
    """A scheduled cursor threshold as the cursor team keeps it."""

    code: str
    label: str
    channel: str
    title: str
    source: str
    row_count: int
    dataset_id: str
    window_days: int
    created_at: int
    status: ScheduledCursorThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledCursorThresholdStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledCursorThresholdStatus) -> bool:
        match self.status:
            case ScheduledCursorThresholdStatus.PROPOSED:
                match next_:
                    case ScheduledCursorThresholdStatus.APPROVED | ScheduledCursorThresholdStatus.WITHDRAWN:
                        return True
                return False
            case ScheduledCursorThresholdStatus.APPROVED:
                match next_:
                    case ScheduledCursorThresholdStatus.WITHDRAWN:
                        return True
                return False
            case ScheduledCursorThresholdStatus.REJECTED:
                return next_ == ScheduledCursorThresholdStatus.WITHDRAWN
        return False

    def move_to(self, next_: ScheduledCursorThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled cursor threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_load(self) -> float:
        return round(float(self.row_count) + float(self.created_at), 2)

    def copy(self) -> ScheduledCursorThreshold:
        return ScheduledCursorThreshold(
            code=self.code,
            label=self.label,
            channel=self.channel,
            title=self.title,
            source=self.source,
            row_count=self.row_count,
            dataset_id=self.dataset_id,
            window_days=self.window_days,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_scheduled_cursor_threshold(code: str, label: str) -> ScheduledCursorThreshold:
    """Starts a scheduled cursor threshold in status proposed."""
    return ScheduledCursorThreshold(
        code=code,
        label=label,
        channel="",
        title="",
        source="",
        row_count=0,
        dataset_id="",
        window_days=0,
        created_at=0,
        status=ScheduledCursorThresholdStatus.PROPOSED,
    )


class ScheduledCursorThresholdRule(Protocol):
    """A rule a scheduled cursor threshold must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledCursorThreshold) -> list[str]: ...


@dataclass
class ScheduledCursorThresholdRequiredTitleRule:
    message: str

    def check(self, item: ScheduledCursorThreshold) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledCursorThresholdWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledCursorThreshold) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class ScheduledCursorThresholdRequiredLabelRule:
    message: str

    def check(self, item: ScheduledCursorThreshold) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledCursorThresholdLabelLengthRule:
    max_length: int

    def check(self, item: ScheduledCursorThreshold) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledCursorThresholdValidator:
    """Runs every rule of a scheduled cursor threshold."""

    rules: list[ScheduledCursorThresholdRule]

    def validate(self, item: ScheduledCursorThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledCursorThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledCursorThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_cursor_threshold_validator() -> ScheduledCursorThresholdValidator:
    return ScheduledCursorThresholdValidator(
        rules=[ScheduledCursorThresholdRequiredTitleRule(message="scheduled cursor threshold needs an entry"), ScheduledCursorThresholdWindowDaysRangeRule(min=64, max=3600), ScheduledCursorThresholdRequiredLabelRule(message="scheduled cursor threshold needs this field"), ScheduledCursorThresholdLabelLengthRule(max_length=1000)],
    )


class ScheduledCursorThresholdModifier(Protocol):
    """One step of the scheduled cursor threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledCursorThreshold, value: float) -> float: ...


@dataclass
class MinimumScheduledCursorThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledCursorThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedScheduledCursorThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledCursorThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledCursorThresholdCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: ScheduledCursorThreshold, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class PercentScheduledCursorThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledCursorThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledCursorThresholdEngine:
    """Runs the scheduled cursor threshold steps in order and keeps a trace of each."""

    steps: list[ScheduledCursorThresholdModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduledCursorThreshold) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[ScheduledCursorThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_scheduled_cursor_threshold_engine(flags: Registry) -> ScheduledCursorThresholdEngine:
    return ScheduledCursorThresholdEngine(
        steps=[MinimumScheduledCursorThresholdAdjuster(minimum=4.3), FlaggedScheduledCursorThresholdAdjuster(flags=flags, flag="scheduled-cursor-threshold-batched", percent=8.6), ScheduledCursorThresholdCreatedAtOffsetAdjuster(weight=0.83), PercentScheduledCursorThresholdAdjuster(percent=-13.5)],
        trace=[],
        floor=3.2,
        ceiling=57406.2,
    )


@dataclass
class ScheduledCursorThresholdReport:
    """Totals of scheduled cursor thresholds by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_scheduled_cursor_threshold_report(
    title: str,
    items: list[ScheduledCursorThreshold],
    clock: Clock,
) -> ScheduledCursorThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledCursorThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_scheduled_cursor_threshold(score: float) -> str:
    """Names the band a scheduled cursor threshold score falls in."""
    if score < 44.0:
        return "watch"
    if score < 56.7:
        return "critical"
    if score < 73.5:
        return "minimal"
    return "elevated"


def scheduled_cursor_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 2622.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 2622.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_scheduled_cursor_threshold_code(code: str) -> str:
    """Puts a scheduled cursor threshold code in its canonical SCT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCT-"):
        return clean
    return f"SCT-{clean.replace(' ', '-')}"


def summarize_scheduled_cursor_milestones_for_threshold(items: list[ScheduledCursorMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_scheduled_cursor_thresholds_from_milestone(
    items: list[ScheduledCursorMilestone],
) -> list[ScheduledCursorThreshold]:
    out: list[ScheduledCursorThreshold] = []
    for item in items:
        derived = new_scheduled_cursor_threshold(item.code + "-copy", item.label())
        out.append(derived)
    return out


def split_scheduled_cursor_threshold(item: ScheduledCursorThreshold) -> str:
    return normalize_scheduled_cursor_milestone_code(item.code)
