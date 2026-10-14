"""Weighted export entries: the record, its validation rules, calculation, reports, and policies."""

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
from acme_data.kit.text import normalize


class WeightedExportEntryStatus(StrEnum):
    """Where a weighted export entry is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class WeightedExportEntry:
    """One weighted export entry, with what the planners need to act on it."""

    code: str
    title: str
    duration_minutes: int
    source: str
    expires_at: int
    description: str
    status: WeightedExportEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedExportEntryStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: WeightedExportEntryStatus) -> bool:
        match self.status:
            case WeightedExportEntryStatus.NEW:
                return next_ == WeightedExportEntryStatus.DONE
            case WeightedExportEntryStatus.QUEUED:
                match next_:
                    case WeightedExportEntryStatus.RUNNING | WeightedExportEntryStatus.FAILED:
                        return True
                return False
            case WeightedExportEntryStatus.RUNNING:
                return next_ == WeightedExportEntryStatus.DONE or next_ == WeightedExportEntryStatus.FAILED
            case WeightedExportEntryStatus.DONE:
                return next_ == WeightedExportEntryStatus.FAILED
        return False

    def move_to(self, next_: WeightedExportEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted export entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_volume(self) -> float:
        return round(float(self.duration_minutes) * float(self.expires_at), 2)

    def copy(self) -> WeightedExportEntry:
        return WeightedExportEntry(
            code=self.code,
            title=self.title,
            duration_minutes=self.duration_minutes,
            source=self.source,
            expires_at=self.expires_at,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_weighted_export_entry(code: str, title: str) -> WeightedExportEntry:
    """Starts a weighted export entry in status new."""
    return WeightedExportEntry(
        code=code,
        title=title,
        duration_minutes=0,
        source="",
        expires_at=0,
        description="",
        status=WeightedExportEntryStatus.NEW,
    )


class WeightedExportEntryRule(Protocol):
    """A rule a weighted export entry must pass. Check returns its problems, or none."""

    def check(self, item: WeightedExportEntry) -> list[str]: ...


@dataclass
class WeightedExportEntryDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: WeightedExportEntry) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class WeightedExportEntryRequiredSourceRule:
    message: str

    def check(self, item: WeightedExportEntry) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedExportEntryRequiredTitleRule:
    message: str

    def check(self, item: WeightedExportEntry) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedExportEntryExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: WeightedExportEntry) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedExportEntryValidator:
    """Runs every rule of a weighted export entry."""

    rules: list[WeightedExportEntryRule]

    def validate(self, item: WeightedExportEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedExportEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedExportEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_export_entry_validator() -> WeightedExportEntryValidator:
    return WeightedExportEntryValidator(
        rules=[WeightedExportEntryDurationMinutesRangeRule(min=16, max=32), WeightedExportEntryRequiredSourceRule(message="weighted export entry needs an entry"), WeightedExportEntryRequiredTitleRule(message="weighted export entry needs this field"), WeightedExportEntryExpiresAtRangeRule(min=120, max=255)],
    )


class WeightedExportEntryStep(Protocol):
    """One step of the weighted export entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedExportEntry, value: float) -> float: ...


@dataclass
class FlaggedWeightedExportEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedExportEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentWeightedExportEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedExportEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedExportEntryExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: WeightedExportEntry, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class RoundingWeightedExportEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedExportEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapWeightedExportEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedExportEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumWeightedExportEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedExportEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class WeightedExportEntryEngine:
    """Runs the weighted export entry steps in order and keeps a trace of each."""

    steps: list[WeightedExportEntryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedExportEntry) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedExportEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_export_entry_engine(flags: Registry) -> WeightedExportEntryEngine:
    return WeightedExportEntryEngine(
        steps=[FlaggedWeightedExportEntryAdjuster(flags=flags, flag="weighted-export-entry-capped", percent=-5.2), PercentWeightedExportEntryAdjuster(percent=17.2), WeightedExportEntryExpiresAtOffsetAdjuster(weight=1.46), RoundingWeightedExportEntryAdjuster(step=0.05), CapWeightedExportEntryAdjuster(cap=38232.0), MinimumWeightedExportEntryAdjuster(minimum=39.6)],
        trace=[],
        floor=2.1,
        ceiling=86084.3,
    )


@dataclass
class WeightedExportEntryReport:
    """Totals of weighted export entries by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_weighted_export_entry_report(
    title: str,
    items: list[WeightedExportEntry],
    clock: Clock,
) -> WeightedExportEntryReport:
    groups: dict[str, list[WeightedExportEntry]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedExportEntry] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return WeightedExportEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_export_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def normalize_weighted_export_entry_code(code: str) -> str:
    """Puts a weighted export entry code in its canonical WEE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WEE-"):
        return clean
    return f"WEE-{clean.replace(' ', '-')}"
