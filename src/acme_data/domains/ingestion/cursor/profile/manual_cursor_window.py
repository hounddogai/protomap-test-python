"""Manual cursor windows: the record, its validation rules, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.checkpoint.connector_request import (
    ConnectorRequest,
    connector_request_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualCursorWindowStatus(StrEnum):
    """Where a manual cursor window is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ManualCursorWindow:
    """The record of a manual cursor window and its current status."""

    code: str
    label: str
    partition: str
    quantity: int
    pinned: bool
    schema_version: int
    updated_at: int
    status: ManualCursorWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualCursorWindowStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ManualCursorWindowStatus) -> bool:
        match self.status:
            case ManualCursorWindowStatus.CREATED:
                match next_:
                    case ManualCursorWindowStatus.PUBLISHED | ManualCursorWindowStatus.RETIRED:
                        return True
                return False
            case ManualCursorWindowStatus.VALIDATED:
                match next_:
                    case ManualCursorWindowStatus.PUBLISHED:
                        return True
                return False
            case ManualCursorWindowStatus.PUBLISHED:
                return next_ == ManualCursorWindowStatus.RETIRED
        return False

    def move_to(self, next_: ManualCursorWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual cursor window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'manual cursor window'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.updated_at) - float(self.schema_version), 2)

    def copy(self) -> ManualCursorWindow:
        return ManualCursorWindow(
            code=self.code,
            label=self.label,
            partition=self.partition,
            quantity=self.quantity,
            pinned=self.pinned,
            schema_version=self.schema_version,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_cursor_window(code: str, label: str) -> ManualCursorWindow:
    """Starts a manual cursor window in status created."""
    return ManualCursorWindow(
        code=code,
        label=label,
        partition="",
        quantity=0,
        pinned=False,
        schema_version=0,
        updated_at=0,
        status=ManualCursorWindowStatus.CREATED,
    )


class ManualCursorWindowRule(Protocol):
    """A rule a manual cursor window must pass. Check returns its problems, or none."""

    def check(self, item: ManualCursorWindow) -> list[str]: ...


@dataclass
class ManualCursorWindowPinnedGuardRule:
    limit: int

    def check(self, item: ManualCursorWindow) -> list[str]:
        if item.pinned and item.quantity > self.limit:
            return [f"quantity {item.quantity} exceeds {self.limit} while pinned"]
        return []


@dataclass
class ManualCursorWindowAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: ManualCursorWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is too long"]
        return []


@dataclass
class ManualCursorWindowRequiredLabelRule:
    message: str

    def check(self, item: ManualCursorWindow) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualCursorWindowQuantityRangeRule:
    min: int
    max: int

    def check(self, item: ManualCursorWindow) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualCursorWindowValidator:
    """Runs every rule of a manual cursor window."""

    rules: list[ManualCursorWindowRule]

    def validate(self, item: ManualCursorWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualCursorWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualCursorWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_cursor_window_validator() -> ManualCursorWindowValidator:
    return ManualCursorWindowValidator(
        rules=[ManualCursorWindowPinnedGuardRule(limit=3600), ManualCursorWindowAllowedPartitionRule(allowed=["lenient", "capped"]), ManualCursorWindowRequiredLabelRule(message="manual cursor window needs an entry"), ManualCursorWindowQuantityRangeRule(min=16, max=86400)],
    )


class ManualCursorWindowFactor(Protocol):
    """One step of the manual cursor window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualCursorWindow, value: float) -> float: ...


@dataclass
class MinimumManualCursorWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualCursorWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapManualCursorWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualCursorWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelManualCursorWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ManualCursorWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ManualCursorWindowEngine:
    """Runs the manual cursor window steps in order and keeps a trace of each."""

    steps: list[ManualCursorWindowFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualCursorWindow) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualCursorWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_cursor_window_engine() -> ManualCursorWindowEngine:
    return ManualCursorWindowEngine(
        steps=[MinimumManualCursorWindowAdjuster(minimum=7.1), CapManualCursorWindowAdjuster(cap=1508.0), LabelManualCursorWindowAdjuster(factors={"central": 1.12, "east": 0.93, "south": 1.13})],
        trace=[],
        floor=0.2,
        ceiling=33216.5,
    )


@dataclass
class ManualCursorWindowReport:
    """Totals of manual cursor windows by label."""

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


def build_manual_cursor_window_report(
    title: str,
    items: list[ManualCursorWindow],
    clock: Clock,
) -> ManualCursorWindowReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return ManualCursorWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def manual_cursor_window_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def manual_cursor_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def summarize_connector_requests_for_window(items: list[ConnectorRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_manual_cursor_windows_from_request(items: list[ConnectorRequest]) -> list[ManualCursorWindow]:
    out: list[ManualCursorWindow] = []
    for item in items:
        derived = new_manual_cursor_window(item.code + "-copy", item.label())
        out.append(derived)
    return out


def rank_manual_cursor_window(item: ManualCursorWindow) -> float:
    return connector_request_weight(2, True)
