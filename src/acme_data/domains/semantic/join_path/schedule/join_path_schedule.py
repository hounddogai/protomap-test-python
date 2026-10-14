"""Join path schedules: the record, its calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class JoinPathScheduleStatus(StrEnum):
    """Where a join path schedule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class JoinPathSchedule:
    """The record of a join path schedule and its current status."""

    code: str
    label: str
    unit: str
    updated_at: int
    summary: str
    batch_size: int
    channel: str
    duration_minutes: int
    window_days: int
    row_count: int
    status: JoinPathScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathScheduleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: JoinPathScheduleStatus) -> bool:
        match self.status:
            case JoinPathScheduleStatus.PROPOSED:
                match next_:
                    case JoinPathScheduleStatus.APPROVED | JoinPathScheduleStatus.WITHDRAWN:
                        return True
                return False
            case JoinPathScheduleStatus.APPROVED:
                match next_:
                    case JoinPathScheduleStatus.REJECTED:
                        return True
                return False
            case JoinPathScheduleStatus.REJECTED:
                return next_ == JoinPathScheduleStatus.WITHDRAWN
        return False

    def move_to(self, next_: JoinPathScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_value(self) -> float:
        return round(float(self.updated_at) - float(self.duration_minutes), 2)

    def copy(self) -> JoinPathSchedule:
        return JoinPathSchedule(
            code=self.code,
            label=self.label,
            unit=self.unit,
            updated_at=self.updated_at,
            summary=self.summary,
            batch_size=self.batch_size,
            channel=self.channel,
            duration_minutes=self.duration_minutes,
            window_days=self.window_days,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_join_path_schedule(code: str, label: str) -> JoinPathSchedule:
    """Starts a join path schedule in status proposed."""
    return JoinPathSchedule(
        code=code,
        label=label,
        unit="",
        updated_at=0,
        summary="",
        batch_size=0,
        channel="",
        duration_minutes=0,
        window_days=0,
        row_count=0,
        status=JoinPathScheduleStatus.PROPOSED,
    )


class JoinPathScheduleModifier(Protocol):
    """One step of the join path schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: JoinPathSchedule, value: float) -> float: ...


@dataclass
class JoinPathScheduleDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: JoinPathSchedule, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class MinimumJoinPathScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: JoinPathSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingJoinPathScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: JoinPathSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class JoinPathScheduleEngine:
    """Runs the join path schedule steps in order and keeps a trace of each."""

    steps: list[JoinPathScheduleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: JoinPathSchedule) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[JoinPathSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_join_path_schedule_engine() -> JoinPathScheduleEngine:
    return JoinPathScheduleEngine(
        steps=[JoinPathScheduleDurationMinutesOffsetAdjuster(weight=1.97), MinimumJoinPathScheduleAdjuster(minimum=22.1), RoundingJoinPathScheduleAdjuster(step=0.25)],
        trace=[],
        floor=3.2,
        ceiling=26479.9,
    )


@dataclass
class JoinPathScheduleView:
    """How screens and exports show a join path schedule."""

    code: str
    label_text: str
    unit: str
    updated_at: str
    summary: str
    batch_size_text: str
    channel: str
    duration_minutes: str
    window_days: str
    row_count: str
    status_label: str


def to_join_path_schedule_view(item: JoinPathSchedule) -> JoinPathScheduleView:
    return JoinPathScheduleView(
        code=truncate(item.code, 64),
        label_text=truncate(item.label, 80),
        unit=truncate(item.unit, 64),
        updated_at=str(item.updated_at),
        summary=item.summary,
        batch_size_text=str(item.batch_size),
        channel=item.channel,
        duration_minutes=str(item.duration_minutes),
        window_days=str(item.window_days),
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_join_path_schedule_views(items: list[JoinPathSchedule]) -> list[JoinPathScheduleView]:
    views: list[JoinPathScheduleView] = []
    for item in items:
        views.append(to_join_path_schedule_view(item))
    return views


def sum_join_path_schedule_view(view: JoinPathScheduleView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_batch_size = int(view.batch_size_text)
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_updated_at) + float(parsed_batch_size) + float(parsed_duration_minutes)


def join_path_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 40769.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 40769.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_join_path_schedule_code(code: str) -> str:
    """Puts a join path schedule code in its canonical JPS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("JPS-"):
        return clean
    return f"JPS-{clean.replace(' ', '-')}"
