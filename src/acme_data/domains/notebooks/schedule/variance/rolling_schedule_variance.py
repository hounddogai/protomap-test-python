"""Rolling schedule variances: the record, its calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingScheduleVarianceStatus(StrEnum):
    """Where a rolling schedule variance is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RollingScheduleVariance:
    """One rolling schedule variance, with what the planners need to act on it."""

    code: str
    title: str
    minimum: float
    floor_value: float
    sequence: int
    notes: str
    status: RollingScheduleVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingScheduleVarianceStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RollingScheduleVarianceStatus) -> bool:
        match self.status:
            case RollingScheduleVarianceStatus.NEW:
                return next_ == RollingScheduleVarianceStatus.QUEUED or next_ == RollingScheduleVarianceStatus.RUNNING
            case RollingScheduleVarianceStatus.QUEUED:
                return next_ == RollingScheduleVarianceStatus.RUNNING
            case RollingScheduleVarianceStatus.RUNNING:
                match next_:
                    case RollingScheduleVarianceStatus.FAILED:
                        return True
                return False
            case RollingScheduleVarianceStatus.DONE:
                match next_:
                    case RollingScheduleVarianceStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingScheduleVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling schedule variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_volume(self) -> float:
        return round(float(self.sequence) * self.floor_value, 2)

    def copy(self) -> RollingScheduleVariance:
        return RollingScheduleVariance(
            code=self.code,
            title=self.title,
            minimum=self.minimum,
            floor_value=self.floor_value,
            sequence=self.sequence,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rolling_schedule_variance(code: str, title: str) -> RollingScheduleVariance:
    """Starts a rolling schedule variance in status new."""
    return RollingScheduleVariance(
        code=code,
        title=title,
        minimum=0.0,
        floor_value=0.0,
        sequence=0,
        notes="",
        status=RollingScheduleVarianceStatus.NEW,
    )


class RollingScheduleVarianceFactor(Protocol):
    """One step of the rolling schedule variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingScheduleVariance, value: float) -> float: ...


@dataclass
class MinimumRollingScheduleVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingScheduleVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingRollingScheduleVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingScheduleVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapRollingScheduleVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingScheduleVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RollingScheduleVarianceEngine:
    """Runs the rolling schedule variance steps in order and keeps a trace of each."""

    steps: list[RollingScheduleVarianceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollingScheduleVariance) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[RollingScheduleVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rolling_schedule_variance_engine() -> RollingScheduleVarianceEngine:
    return RollingScheduleVarianceEngine(
        steps=[MinimumRollingScheduleVarianceAdjuster(minimum=38.3), RoundingRollingScheduleVarianceAdjuster(step=0.25), CapRollingScheduleVarianceAdjuster(cap=27008.0)],
        trace=[],
        floor=3.5,
        ceiling=16012.5,
    )


@dataclass
class RollingScheduleVarianceView:
    """How screens and exports show a rolling schedule variance."""

    code: str
    title_text: str
    minimum: str
    floor_value_text: str
    sequence: str
    notes: str
    status_label: str


def to_rolling_schedule_variance_view(item: RollingScheduleVariance) -> RollingScheduleVarianceView:
    return RollingScheduleVarianceView(
        code=item.code,
        title_text=item.title,
        minimum=format(item.minimum, ".2f"),
        floor_value_text=format(item.floor_value, ".2f"),
        sequence=str(item.sequence),
        notes=truncate(item.notes, 120),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_schedule_variance_views(items: list[RollingScheduleVariance]) -> list[RollingScheduleVarianceView]:
    views: list[RollingScheduleVarianceView] = []
    for item in items:
        views.append(to_rolling_schedule_variance_view(item))
    return views


def sum_rolling_schedule_variance_view(view: RollingScheduleVarianceView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_floor_value = float(view.floor_value_text)
    parsed_sequence = int(view.sequence)
    return parsed_minimum + parsed_floor_value + float(parsed_sequence)


@dataclass
class RollingScheduleVarianceReport:
    """Totals of rolling schedule variances by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_rolling_schedule_variance_report(
    title: str,
    items: list[RollingScheduleVariance],
    clock: Clock,
) -> RollingScheduleVarianceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return RollingScheduleVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_schedule_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def rolling_schedule_variance_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_rolling_schedule_variance_code(code: str) -> str:
    """Puts a rolling schedule variance code in its canonical RSV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSV-"):
        return clean
    return f"RSV-{clean.replace(' ', '-')}"
