"""Schedule slots: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduleSlotStatus(StrEnum):
    """Where a schedule slot is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ScheduleSlot:
    """A schedule slot. Its code is unique within a tenant."""

    code: str
    name: str
    budget: float
    retries: int
    source: str
    status: ScheduleSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleSlotStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduleSlotStatus) -> bool:
        match self.status:
            case ScheduleSlotStatus.CREATED:
                return next_ == ScheduleSlotStatus.VALIDATED or next_ == ScheduleSlotStatus.RETIRED
            case ScheduleSlotStatus.VALIDATED:
                match next_:
                    case ScheduleSlotStatus.PUBLISHED | ScheduleSlotStatus.RETIRED:
                        return True
                return False
            case ScheduleSlotStatus.PUBLISHED:
                match next_:
                    case ScheduleSlotStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduleSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'schedule slot'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.retries) + self.budget, 2)

    def copy(self) -> ScheduleSlot:
        return ScheduleSlot(
            code=self.code,
            name=self.name,
            budget=self.budget,
            retries=self.retries,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_schedule_slot(code: str, name: str) -> ScheduleSlot:
    """Starts a schedule slot in status created."""
    return ScheduleSlot(code=code, name=name, budget=0.0, retries=0, source="", status=ScheduleSlotStatus.CREATED)


class ScheduleSlotRule(Protocol):
    """A rule a schedule slot must pass. Check returns its problems, or none."""

    def check(self, item: ScheduleSlot) -> list[str]: ...


@dataclass
class ScheduleSlotRequiredNameRule:
    message: str

    def check(self, item: ScheduleSlot) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleSlotBudgetRangeRule:
    min: float
    max: float

    def check(self, item: ScheduleSlot) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduleSlotCodeLengthRule:
    max_length: int

    def check(self, item: ScheduleSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleSlotValidator:
    """Runs every rule of a schedule slot."""

    rules: list[ScheduleSlotRule]

    def validate(self, item: ScheduleSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduleSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduleSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_slot_validator() -> ScheduleSlotValidator:
    return ScheduleSlotValidator(
        rules=[ScheduleSlotRequiredNameRule(message="schedule slot needs a value"), ScheduleSlotBudgetRangeRule(min=5.6, max=525.0), ScheduleSlotCodeLengthRule(max_length=120)],
    )


class ScheduleSlotFactor(Protocol):
    """One step of the schedule slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduleSlot, value: float) -> float: ...


@dataclass
class CapScheduleSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduleSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingScheduleSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduleSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumScheduleSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduleSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedScheduleSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduleSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentScheduleSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduleSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourceScheduleSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: ScheduleSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ScheduleSlotEngine:
    """Runs the schedule slot steps in order and keeps a trace of each."""

    steps: list[ScheduleSlotFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduleSlot) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduleSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_schedule_slot_engine(flags: Registry) -> ScheduleSlotEngine:
    return ScheduleSlotEngine(
        steps=[CapScheduleSlotAdjuster(cap=28114.0), RoundingScheduleSlotAdjuster(step=0.1), MinimumScheduleSlotAdjuster(minimum=39.4), FlaggedScheduleSlotAdjuster(flags=flags, flag="schedule-slot-primary", percent=-8.9), PercentScheduleSlotAdjuster(percent=-21.3), SourceScheduleSlotAdjuster(factors={"central": 1.2, "east": 1.39})],
        trace=[],
        floor=3.0,
        ceiling=73395.7,
    )


@dataclass
class ScheduleSlotView:
    """How screens and exports show a schedule slot."""

    code: str
    name: str
    budget: str
    retries_text: str
    source: str
    status_label: str


def to_schedule_slot_view(item: ScheduleSlot) -> ScheduleSlotView:
    return ScheduleSlotView(
        code=item.code,
        name=truncate(item.name, 120),
        budget=format(item.budget, ".2f"),
        retries_text=str(item.retries),
        source=truncate(item.source, 40),
        status_label=f"{item.status}".upper(),
    )


def to_schedule_slot_views(items: list[ScheduleSlot]) -> list[ScheduleSlotView]:
    views: list[ScheduleSlotView] = []
    for item in items:
        views.append(to_schedule_slot_view(item))
    return views


def sum_schedule_slot_view(view: ScheduleSlotView) -> float:
    parsed_budget = float(view.budget)
    parsed_retries = int(view.retries_text)
    return parsed_budget + float(parsed_retries)


@dataclass
class ScheduleSlotReport:
    """Totals of schedule slots by source."""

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


def build_schedule_slot_report(title: str, items: list[ScheduleSlot], clock: Clock) -> ScheduleSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return ScheduleSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def schedule_slot_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def schedule_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 72043.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 72043.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_schedule_slot(score: float) -> str:
    """Names the band a schedule slot score falls in."""
    if score < 14.1:
        return "minimal"
    if score < 14.9:
        return "ok"
    if score < 52.1:
        return "high"
    if score < 76.1:
        return "elevated"
    return "critical"
