"""Cursor cycles: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CursorCycleStatus(StrEnum):
    """Where a cursor cycle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CursorCycle:
    """A cursor cycle as the cursor team keeps it."""

    code: str
    label: str
    duration_minutes: int
    watermark: int
    ceiling: float
    notes: str
    schema_version: int
    floor_value: float
    ratio: float
    cost: float
    status: CursorCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorCycleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CursorCycleStatus) -> bool:
        match self.status:
            case CursorCycleStatus.PROPOSED:
                return next_ == CursorCycleStatus.REJECTED or next_ == CursorCycleStatus.WITHDRAWN
            case CursorCycleStatus.APPROVED:
                match next_:
                    case CursorCycleStatus.REJECTED | CursorCycleStatus.WITHDRAWN:
                        return True
                return False
            case CursorCycleStatus.REJECTED:
                return next_ == CursorCycleStatus.WITHDRAWN
        return False

    def move_to(self, next_: CursorCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_volume(self) -> float:
        return round(self.ratio * self.cost, 2)

    def copy(self) -> CursorCycle:
        return CursorCycle(
            code=self.code,
            label=self.label,
            duration_minutes=self.duration_minutes,
            watermark=self.watermark,
            ceiling=self.ceiling,
            notes=self.notes,
            schema_version=self.schema_version,
            floor_value=self.floor_value,
            ratio=self.ratio,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_cursor_cycle(code: str, label: str) -> CursorCycle:
    """Starts a cursor cycle in status proposed."""
    return CursorCycle(
        code=code,
        label=label,
        duration_minutes=0,
        watermark=0,
        ceiling=0.0,
        notes="",
        schema_version=0,
        floor_value=0.0,
        ratio=0.0,
        cost=0.0,
        status=CursorCycleStatus.PROPOSED,
    )


class CursorCycleRule(Protocol):
    """A rule a cursor cycle must pass. Check returns its problems, or none."""

    def check(self, item: CursorCycle) -> list[str]: ...


@dataclass
class CursorCycleSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: CursorCycle) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CursorCycleRequiredCodeRule:
    message: str

    def check(self, item: CursorCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorCycleLabelLengthRule:
    max_length: int

    def check(self, item: CursorCycle) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorCycleCodePrefixRule:
    prefix: str

    def check(self, item: CursorCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CursorCycleWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: CursorCycle) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CursorCycleValidator:
    """Runs every rule of a cursor cycle."""

    rules: list[CursorCycleRule]

    def validate(self, item: CursorCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CursorCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_cycle_validator() -> CursorCycleValidator:
    return CursorCycleValidator(
        rules=[CursorCycleSchemaVersionRangeRule(min=1000, max=1000), CursorCycleRequiredCodeRule(message="cursor cycle needs this field"), CursorCycleLabelLengthRule(max_length=32), CursorCycleCodePrefixRule(prefix="Q"), CursorCycleWatermarkRangeRule(min=80, max=3600)],
    )


@dataclass
class CursorCycleView:
    """How screens and exports show a cursor cycle."""

    code: str
    label_text: str
    duration_minutes: str
    watermark: str
    ceiling: str
    notes: str
    schema_version: str
    floor_value: str
    ratio: str
    cost: str
    status_label: str


def to_cursor_cycle_view(item: CursorCycle) -> CursorCycleView:
    return CursorCycleView(
        code=item.code,
        label_text=item.label,
        duration_minutes=str(item.duration_minutes),
        watermark=str(item.watermark),
        ceiling=format(item.ceiling, ".2f"),
        notes=truncate(item.notes, 64),
        schema_version=str(item.schema_version),
        floor_value=format(item.floor_value, ".2f"),
        ratio=format(item.ratio, ".2f"),
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_cursor_cycle_views(items: list[CursorCycle]) -> list[CursorCycleView]:
    views: list[CursorCycleView] = []
    for item in items:
        views.append(to_cursor_cycle_view(item))
    return views


def sum_cursor_cycle_view(view: CursorCycleView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_watermark = int(view.watermark)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_duration_minutes) + float(parsed_watermark) + parsed_ceiling


@dataclass
class CursorCycleReport:
    """Totals of cursor cycles by label."""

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


def build_cursor_cycle_report(title: str, items: list[CursorCycle], clock: Clock) -> CursorCycleReport:
    groups: dict[str, list[CursorCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CursorCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return CursorCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def cursor_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.55
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def cursor_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def cursor_cycle_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
