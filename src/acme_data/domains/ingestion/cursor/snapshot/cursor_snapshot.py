"""Cursor snapshots: the record, its validation rules, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.sync_run.cycle.lenient_sync_run_cycle import lenient_sync_run_cycle_weight
from acme_data.domains.ingestion.sync_run.cycle.sync_run_tier import SyncRunTier
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CursorSnapshotStatus(StrEnum):
    """Where a cursor snapshot is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CursorSnapshot:
    """The record of a cursor snapshot and its current status."""

    code: str
    title: str
    category: str
    visible: bool
    tags: list[str]
    expires_at: int
    pinned: bool
    column: str
    status: CursorSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorSnapshotStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CursorSnapshotStatus) -> bool:
        match self.status:
            case CursorSnapshotStatus.PLANNED:
                match next_:
                    case CursorSnapshotStatus.IN_PROGRESS:
                        return True
                return False
            case CursorSnapshotStatus.SCHEDULED:
                match next_:
                    case CursorSnapshotStatus.COMPLETED:
                        return True
                return False
            case CursorSnapshotStatus.IN_PROGRESS:
                return next_ == CursorSnapshotStatus.COMPLETED
            case CursorSnapshotStatus.COMPLETED:
                match next_:
                    case CursorSnapshotStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: CursorSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.expires_at)

    def copy(self) -> CursorSnapshot:
        return CursorSnapshot(
            code=self.code,
            title=self.title,
            category=self.category,
            visible=self.visible,
            tags=self.tags,
            expires_at=self.expires_at,
            pinned=self.pinned,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_cursor_snapshot(code: str, title: str) -> CursorSnapshot:
    """Starts a cursor snapshot in status planned."""
    return CursorSnapshot(
        code=code,
        title=title,
        category="",
        visible=False,
        tags=[],
        expires_at=0,
        pinned=False,
        column="",
        status=CursorSnapshotStatus.PLANNED,
    )


class CursorSnapshotRule(Protocol):
    """A rule a cursor snapshot must pass. Check returns its problems, or none."""

    def check(self, item: CursorSnapshot) -> list[str]: ...


@dataclass
class CursorSnapshotCodePrefixRule:
    prefix: str

    def check(self, item: CursorSnapshot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CursorSnapshotRequiredTitleRule:
    message: str

    def check(self, item: CursorSnapshot) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: CursorSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorSnapshotCategoryLengthRule:
    max_length: int

    def check(self, item: CursorSnapshot) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorSnapshotRequiredColumnRule:
    message: str

    def check(self, item: CursorSnapshot) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorSnapshotValidator:
    """Runs every rule of a cursor snapshot."""

    rules: list[CursorSnapshotRule]

    def validate(self, item: CursorSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CursorSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_snapshot_validator() -> CursorSnapshotValidator:
    return CursorSnapshotValidator(
        rules=[CursorSnapshotCodePrefixRule(prefix="ACM"), CursorSnapshotRequiredTitleRule(message="cursor snapshot needs an entry"), CursorSnapshotCodeLengthRule(max_length=32), CursorSnapshotCategoryLengthRule(max_length=120), CursorSnapshotRequiredColumnRule(message="cursor snapshot needs an entry")],
    )


class CursorSnapshotModifier(Protocol):
    """One step of the cursor snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CursorSnapshot, value: float) -> float: ...


@dataclass
class RoundingCursorSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CursorSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredCursorSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CursorSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentCursorSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CursorSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CursorSnapshotEngine:
    """Runs the cursor snapshot steps in order and keeps a trace of each."""

    steps: list[CursorSnapshotModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CursorSnapshot) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CursorSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_cursor_snapshot_engine() -> CursorSnapshotEngine:
    return CursorSnapshotEngine(
        steps=[RoundingCursorSnapshotAdjuster(step=0.1), TieredCursorSnapshotAdjuster(bounds=[2236.0, 3446.0, 3854.0, 7878.0], rates=[1.16, 1.07, 1.18, 0.97]), PercentCursorSnapshotAdjuster(percent=-19.1)],
        trace=[],
        floor=1.1,
        ceiling=4725.0,
    )


@dataclass
class CursorSnapshotReport:
    """Totals of cursor snapshots by category."""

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


def build_cursor_snapshot_report(title: str, items: list[CursorSnapshot], clock: Clock) -> CursorSnapshotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return CursorSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_cursor_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def cursor_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def normalize_cursor_snapshot_code(code: str) -> str:
    """Puts a cursor snapshot code in its canonical CS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CS-"):
        return clean
    return f"CS-{clean.replace(' ', '-')}"


def summarize_sync_run_tiers_for_snapshot(items: list[SyncRunTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_cursor_snapshots_from_tier(items: list[SyncRunTier]) -> list[CursorSnapshot]:
    out: list[CursorSnapshot] = []
    for item in items:
        derived = new_cursor_snapshot(item.code + "-next", item.label())
        out.append(derived)
    return out


def compute_cursor_snapshot(item: CursorSnapshot) -> float:
    return lenient_sync_run_cycle_weight(2, True)
