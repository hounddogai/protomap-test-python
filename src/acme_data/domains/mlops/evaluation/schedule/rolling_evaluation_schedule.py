"""Rolling evaluation schedules: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingEvaluationScheduleStatus(StrEnum):
    """Where a rolling evaluation schedule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollingEvaluationSchedule:
    """A rolling evaluation schedule. Its code is unique within a tenant."""

    code: str
    name: str
    model_id: str
    floor_value: float
    visible: bool
    status: RollingEvaluationScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingEvaluationScheduleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollingEvaluationScheduleStatus) -> bool:
        match self.status:
            case RollingEvaluationScheduleStatus.PROPOSED:
                return next_ == RollingEvaluationScheduleStatus.APPROVED or next_ == RollingEvaluationScheduleStatus.REJECTED
            case RollingEvaluationScheduleStatus.APPROVED:
                match next_:
                    case RollingEvaluationScheduleStatus.REJECTED | RollingEvaluationScheduleStatus.WITHDRAWN:
                        return True
                return False
            case RollingEvaluationScheduleStatus.REJECTED:
                return next_ == RollingEvaluationScheduleStatus.WITHDRAWN
        return False

    def move_to(self, next_: RollingEvaluationScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling evaluation schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return self.floor_value

    def copy(self) -> RollingEvaluationSchedule:
        return RollingEvaluationSchedule(
            code=self.code,
            name=self.name,
            model_id=self.model_id,
            floor_value=self.floor_value,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rolling_evaluation_schedule(code: str, name: str) -> RollingEvaluationSchedule:
    """Starts a rolling evaluation schedule in status proposed."""
    return RollingEvaluationSchedule(
        code=code,
        name=name,
        model_id="",
        floor_value=0.0,
        visible=False,
        status=RollingEvaluationScheduleStatus.PROPOSED,
    )


class RollingEvaluationScheduleRule(Protocol):
    """A rule a rolling evaluation schedule must pass. Check returns its problems, or none."""

    def check(self, item: RollingEvaluationSchedule) -> list[str]: ...


@dataclass
class RollingEvaluationScheduleAllowedNameRule:
    allowed: list[str]

    def check(self, item: RollingEvaluationSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is missing"]
        return []


@dataclass
class RollingEvaluationScheduleNameLengthRule:
    max_length: int

    def check(self, item: RollingEvaluationSchedule) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingEvaluationScheduleRequiredModelIdRule:
    message: str

    def check(self, item: RollingEvaluationSchedule) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingEvaluationScheduleValidator:
    """Runs every rule of a rolling evaluation schedule."""

    rules: list[RollingEvaluationScheduleRule]

    def validate(self, item: RollingEvaluationSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingEvaluationSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingEvaluationSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_evaluation_schedule_validator() -> RollingEvaluationScheduleValidator:
    return RollingEvaluationScheduleValidator(
        rules=[RollingEvaluationScheduleAllowedNameRule(allowed=["strict", "batched", "rolling"]), RollingEvaluationScheduleNameLengthRule(max_length=3600), RollingEvaluationScheduleRequiredModelIdRule(message="rolling evaluation schedule needs this field")],
    )


class RollingEvaluationScheduleStep(Protocol):
    """One step of the rolling evaluation schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingEvaluationSchedule, value: float) -> float: ...


@dataclass
class RollingEvaluationScheduleFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: RollingEvaluationSchedule, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class FlaggedRollingEvaluationScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingEvaluationSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentRollingEvaluationScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingEvaluationSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRollingEvaluationScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingEvaluationSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingRollingEvaluationScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingEvaluationSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RollingEvaluationScheduleEngine:
    """Runs the rolling evaluation schedule steps in order and keeps a trace of each."""

    steps: list[RollingEvaluationScheduleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingEvaluationSchedule) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingEvaluationSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_evaluation_schedule_engine(flags: Registry) -> RollingEvaluationScheduleEngine:
    return RollingEvaluationScheduleEngine(
        steps=[RollingEvaluationScheduleFloorValueOffsetAdjuster(weight=0.85), FlaggedRollingEvaluationScheduleAdjuster(flags=flags, flag="rolling-evaluation-schedule-scheduled", percent=-0.7), PercentRollingEvaluationScheduleAdjuster(percent=3.5), CapRollingEvaluationScheduleAdjuster(cap=4534.0), RoundingRollingEvaluationScheduleAdjuster(step=1.0)],
        trace=[],
        floor=0.3,
        ceiling=88053.6,
    )


@dataclass
class RollingEvaluationScheduleView:
    """How screens and exports show a rolling evaluation schedule."""

    code: str
    name_text: str
    model_id_text: str
    floor_value: str
    visible_text: str
    status_label: str


def to_rolling_evaluation_schedule_view(item: RollingEvaluationSchedule) -> RollingEvaluationScheduleView:
    return RollingEvaluationScheduleView(
        code=truncate(item.code, 40),
        name_text=item.name,
        model_id_text=truncate(item.model_id, 120),
        floor_value=format(item.floor_value, ".2f"),
        visible_text=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_rolling_evaluation_schedule_views(
    items: list[RollingEvaluationSchedule],
) -> list[RollingEvaluationScheduleView]:
    views: list[RollingEvaluationScheduleView] = []
    for item in items:
        views.append(to_rolling_evaluation_schedule_view(item))
    return views


def sum_rolling_evaluation_schedule_view(view: RollingEvaluationScheduleView) -> float:
    parsed_floor_value = float(view.floor_value)
    return parsed_floor_value


@dataclass
class RollingEvaluationScheduleReport:
    """Totals of rolling evaluation schedules by name."""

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


def build_rolling_evaluation_schedule_report(
    title: str,
    items: list[RollingEvaluationSchedule],
    clock: Clock,
) -> RollingEvaluationScheduleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return RollingEvaluationScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_rolling_evaluation_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rolling_evaluation_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.55
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def rolling_evaluation_schedule_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
