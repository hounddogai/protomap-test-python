"""Cursor schedules: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CursorScheduleStatus(StrEnum):
    """Where a cursor schedule is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CursorSchedule:
    """A cursor schedule as the cursor team keeps it."""

    code: str
    label: str
    window_days: int
    row_count: int
    country: str
    status: CursorScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorScheduleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CursorScheduleStatus) -> bool:
        match self.status:
            case CursorScheduleStatus.CREATED:
                return next_ == CursorScheduleStatus.VALIDATED
            case CursorScheduleStatus.VALIDATED:
                match next_:
                    case CursorScheduleStatus.PUBLISHED | CursorScheduleStatus.RETIRED:
                        return True
                return False
            case CursorScheduleStatus.PUBLISHED:
                match next_:
                    case CursorScheduleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CursorScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_total(self) -> float:
        return round(float(self.window_days) + float(self.row_count), 2)

    def copy(self) -> CursorSchedule:
        return CursorSchedule(
            code=self.code,
            label=self.label,
            window_days=self.window_days,
            row_count=self.row_count,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_cursor_schedule(code: str, label: str) -> CursorSchedule:
    """Starts a cursor schedule in status created."""
    return CursorSchedule(
        code=code,
        label=label,
        window_days=0,
        row_count=0,
        country="",
        status=CursorScheduleStatus.CREATED,
    )


class CursorScheduleRule(Protocol):
    """A rule a cursor schedule must pass. Check returns its problems, or none."""

    def check(self, item: CursorSchedule) -> list[str]: ...


@dataclass
class CursorScheduleWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: CursorSchedule) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class CursorScheduleRequiredCountryRule:
    message: str

    def check(self, item: CursorSchedule) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorScheduleRequiredLabelRule:
    message: str

    def check(self, item: CursorSchedule) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorScheduleValidator:
    """Runs every rule of a cursor schedule."""

    rules: list[CursorScheduleRule]

    def validate(self, item: CursorSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CursorSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_schedule_validator() -> CursorScheduleValidator:
    return CursorScheduleValidator(
        rules=[CursorScheduleWindowDaysRangeRule(min=64, max=120), CursorScheduleRequiredCountryRule(message="cursor schedule needs a value"), CursorScheduleRequiredLabelRule(message="cursor schedule needs a value")],
    )


class CursorScheduleModifier(Protocol):
    """One step of the cursor schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CursorSchedule, value: float) -> float: ...


@dataclass
class TieredCursorScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CursorSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentCursorScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CursorSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingCursorScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CursorSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CursorScheduleRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: CursorSchedule, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class CountryCursorScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: CursorSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CursorScheduleEngine:
    """Runs the cursor schedule steps in order and keeps a trace of each."""

    steps: list[CursorScheduleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CursorSchedule) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[CursorSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_cursor_schedule_engine() -> CursorScheduleEngine:
    return CursorScheduleEngine(
        steps=[TieredCursorScheduleAdjuster(bounds=[5249.0, 9671.0], rates=[1.05, 1.19]), PercentCursorScheduleAdjuster(percent=2.1), RoundingCursorScheduleAdjuster(step=5.0), CursorScheduleRowCountOffsetAdjuster(weight=0.14), CountryCursorScheduleAdjuster(factors={"east": 0.77, "south": 0.77, "retail": 1.15})],
        trace=[],
        floor=2.9,
        ceiling=42252.7,
    )


@dataclass
class CursorScheduleView:
    """How screens and exports show a cursor schedule."""

    code: str
    label: str
    window_days: str
    row_count_text: str
    country: str
    status_label: str


def to_cursor_schedule_view(item: CursorSchedule) -> CursorScheduleView:
    return CursorScheduleView(
        code=truncate(item.code, 80),
        label=truncate(item.label, 120),
        window_days=str(item.window_days),
        row_count_text=str(item.row_count),
        country=item.country,
        status_label=f"{item.status}".upper(),
    )


def to_cursor_schedule_views(items: list[CursorSchedule]) -> list[CursorScheduleView]:
    views: list[CursorScheduleView] = []
    for item in items:
        views.append(to_cursor_schedule_view(item))
    return views


def sum_cursor_schedule_view(view: CursorScheduleView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_row_count = int(view.row_count_text)
    return float(parsed_window_days) + float(parsed_row_count)


@dataclass
class CursorScheduleReport:
    """Totals of cursor schedules by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_cursor_schedule_report(title: str, items: list[CursorSchedule], clock: Clock) -> CursorScheduleReport:
    groups: dict[str, list[CursorSchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CursorSchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return CursorScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def cursor_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def normalize_cursor_schedule_code(code: str) -> str:
    """Puts a cursor schedule code in its canonical CS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CS-"):
        return clean
    return f"CS-{clean.replace(' ', '-')}"


def probe_cursor_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cursor-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def cursor_schedule_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
