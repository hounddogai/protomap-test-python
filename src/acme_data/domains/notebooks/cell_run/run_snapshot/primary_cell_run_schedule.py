"""Primary cell run schedules: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryCellRunScheduleStatus(StrEnum):
    """Where a primary cell run schedule is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryCellRunSchedule:
    """A primary cell run schedule. Its code is unique within a tenant."""

    code: str
    title: str
    model_id: str
    attempts: int
    threshold: float
    duration_minutes: int
    status: PrimaryCellRunScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryCellRunScheduleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryCellRunScheduleStatus) -> bool:
        match self.status:
            case PrimaryCellRunScheduleStatus.DRAFT:
                match next_:
                    case PrimaryCellRunScheduleStatus.CLOSED:
                        return True
                return False
            case PrimaryCellRunScheduleStatus.PENDING:
                return next_ == PrimaryCellRunScheduleStatus.CLOSED
            case PrimaryCellRunScheduleStatus.ACTIVE:
                return next_ == PrimaryCellRunScheduleStatus.SUSPENDED or next_ == PrimaryCellRunScheduleStatus.CLOSED
            case PrimaryCellRunScheduleStatus.SUSPENDED:
                return next_ == PrimaryCellRunScheduleStatus.CLOSED
        return False

    def move_to(self, next_: PrimaryCellRunScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary cell run schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'primary cell run schedule'} {self.code}"

    def net_volume(self) -> float:
        return round(self.threshold * float(self.duration_minutes), 2)

    def copy(self) -> PrimaryCellRunSchedule:
        return PrimaryCellRunSchedule(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            attempts=self.attempts,
            threshold=self.threshold,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_cell_run_schedule(code: str, title: str) -> PrimaryCellRunSchedule:
    """Starts a primary cell run schedule in status draft."""
    return PrimaryCellRunSchedule(
        code=code,
        title=title,
        model_id="",
        attempts=0,
        threshold=0.0,
        duration_minutes=0,
        status=PrimaryCellRunScheduleStatus.DRAFT,
    )


class PrimaryCellRunScheduleRule(Protocol):
    """A rule a primary cell run schedule must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryCellRunSchedule) -> list[str]: ...


@dataclass
class PrimaryCellRunScheduleRequiredTitleRule:
    message: str

    def check(self, item: PrimaryCellRunSchedule) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryCellRunScheduleCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryCellRunSchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryCellRunScheduleCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryCellRunSchedule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryCellRunScheduleValidator:
    """Runs every rule of a primary cell run schedule."""

    rules: list[PrimaryCellRunScheduleRule]

    def validate(self, item: PrimaryCellRunSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryCellRunSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryCellRunSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_cell_run_schedule_validator() -> PrimaryCellRunScheduleValidator:
    return PrimaryCellRunScheduleValidator(
        rules=[PrimaryCellRunScheduleRequiredTitleRule(message="primary cell run schedule needs an entry"), PrimaryCellRunScheduleCodeLengthRule(max_length=1000), PrimaryCellRunScheduleCodePrefixRule(prefix="X")],
    )


@dataclass
class PrimaryCellRunScheduleView:
    """How screens and exports show a primary cell run schedule."""

    code: str
    title: str
    model_id: str
    attempts: str
    threshold_text: str
    duration_minutes_text: str
    status_label: str


def to_primary_cell_run_schedule_view(item: PrimaryCellRunSchedule) -> PrimaryCellRunScheduleView:
    return PrimaryCellRunScheduleView(
        code=truncate(item.code, 64),
        title=truncate(item.title, 40),
        model_id=item.model_id,
        attempts=str(item.attempts),
        threshold_text=format(item.threshold, ".2f"),
        duration_minutes_text=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_primary_cell_run_schedule_views(items: list[PrimaryCellRunSchedule]) -> list[PrimaryCellRunScheduleView]:
    views: list[PrimaryCellRunScheduleView] = []
    for item in items:
        views.append(to_primary_cell_run_schedule_view(item))
    return views


def sum_primary_cell_run_schedule_view(view: PrimaryCellRunScheduleView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_threshold = float(view.threshold_text)
    parsed_duration_minutes = int(view.duration_minutes_text)
    return float(parsed_attempts) + parsed_threshold + float(parsed_duration_minutes)


@dataclass
class PrimaryCellRunScheduleReport:
    """Totals of primary cell run schedules by title."""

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


def build_primary_cell_run_schedule_report(
    title: str,
    items: list[PrimaryCellRunSchedule],
    clock: Clock,
) -> PrimaryCellRunScheduleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryCellRunScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_primary_cell_run_schedule(score: float) -> str:
    """Names the band a primary cell run schedule score falls in."""
    if score < 30.6:
        return "critical"
    if score < 83.8:
        return "minimal"
    return "watch"


def primary_cell_run_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.75
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
