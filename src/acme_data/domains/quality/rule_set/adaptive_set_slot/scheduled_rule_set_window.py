"""Scheduled rule set windows: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledRuleSetWindowStatus(StrEnum):
    """Where a scheduled rule set window is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledRuleSetWindow:
    """The record of a scheduled rule set window and its current status."""

    code: str
    name: str
    label: str
    row_count: int
    capacity: int
    timezone: str
    model_id: str
    discount: float
    status: ScheduledRuleSetWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledRuleSetWindowStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledRuleSetWindowStatus) -> bool:
        match self.status:
            case ScheduledRuleSetWindowStatus.REQUESTED:
                match next_:
                    case ScheduledRuleSetWindowStatus.GRANTED:
                        return True
                return False
            case ScheduledRuleSetWindowStatus.GRANTED:
                return next_ == ScheduledRuleSetWindowStatus.EXPIRED
            case ScheduledRuleSetWindowStatus.REVOKED:
                match next_:
                    case ScheduledRuleSetWindowStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledRuleSetWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled rule set window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_value(self) -> float:
        return round(self.discount * float(self.capacity), 2)

    def copy(self) -> ScheduledRuleSetWindow:
        return ScheduledRuleSetWindow(
            code=self.code,
            name=self.name,
            label=self.label,
            row_count=self.row_count,
            capacity=self.capacity,
            timezone=self.timezone,
            model_id=self.model_id,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_rule_set_window(code: str, name: str) -> ScheduledRuleSetWindow:
    """Starts a scheduled rule set window in status requested."""
    return ScheduledRuleSetWindow(
        code=code,
        name=name,
        label="",
        row_count=0,
        capacity=0,
        timezone="",
        model_id="",
        discount=0.0,
        status=ScheduledRuleSetWindowStatus.REQUESTED,
    )


class ScheduledRuleSetWindowRule(Protocol):
    """A rule a scheduled rule set window must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledRuleSetWindow) -> list[str]: ...


@dataclass
class ScheduledRuleSetWindowCapacityRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledRuleSetWindow) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledRuleSetWindowAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ScheduledRuleSetWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is inconsistent"]
        return []


@dataclass
class ScheduledRuleSetWindowTimezoneLengthRule:
    max_length: int

    def check(self, item: ScheduledRuleSetWindow) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledRuleSetWindowRequiredNameRule:
    message: str

    def check(self, item: ScheduledRuleSetWindow) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledRuleSetWindowRowCountRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledRuleSetWindow) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class ScheduledRuleSetWindowDiscountRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledRuleSetWindow) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledRuleSetWindowValidator:
    """Runs every rule of a scheduled rule set window."""

    rules: list[ScheduledRuleSetWindowRule]

    def validate(self, item: ScheduledRuleSetWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledRuleSetWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledRuleSetWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_rule_set_window_validator() -> ScheduledRuleSetWindowValidator:
    return ScheduledRuleSetWindowValidator(
        rules=[ScheduledRuleSetWindowCapacityRangeRule(min=32, max=1000), ScheduledRuleSetWindowAllowedLabelRule(allowed=["seasonal"]), ScheduledRuleSetWindowTimezoneLengthRule(max_length=120), ScheduledRuleSetWindowRequiredNameRule(message="scheduled rule set window needs an entry"), ScheduledRuleSetWindowRowCountRangeRule(min=16, max=80), ScheduledRuleSetWindowDiscountRangeRule(min=0.9, max=4258.4)],
    )


class ScheduledRuleSetWindowStep(Protocol):
    """One step of the scheduled rule set window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledRuleSetWindow, value: float) -> float: ...


@dataclass
class NameScheduledRuleSetWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ScheduledRuleSetWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapScheduledRuleSetWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledRuleSetWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingScheduledRuleSetWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledRuleSetWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ScheduledRuleSetWindowCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: ScheduledRuleSetWindow, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class FlaggedScheduledRuleSetWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledRuleSetWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumScheduledRuleSetWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledRuleSetWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ScheduledRuleSetWindowEngine:
    """Runs the scheduled rule set window steps in order and keeps a trace of each."""

    steps: list[ScheduledRuleSetWindowStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledRuleSetWindow) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[ScheduledRuleSetWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_rule_set_window_engine(flags: Registry) -> ScheduledRuleSetWindowEngine:
    return ScheduledRuleSetWindowEngine(
        steps=[NameScheduledRuleSetWindowAdjuster(factors={"west": 0.89, "retail": 0.89, "online": 1.19}), CapScheduledRuleSetWindowAdjuster(cap=34137.0), RoundingScheduledRuleSetWindowAdjuster(step=0.5), ScheduledRuleSetWindowCapacityOffsetAdjuster(weight=0.15), FlaggedScheduledRuleSetWindowAdjuster(flags=flags, flag="scheduled-rule-set-window-weighted", percent=2.0), MinimumScheduledRuleSetWindowAdjuster(minimum=11.7)],
        trace=[],
        floor=3.6,
        ceiling=6209.5,
    )


@dataclass
class ScheduledRuleSetWindowReport:
    """Totals of scheduled rule set windows by name."""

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


def build_scheduled_rule_set_window_report(
    title: str,
    items: list[ScheduledRuleSetWindow],
    clock: Clock,
) -> ScheduledRuleSetWindowReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledRuleSetWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_rule_set_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def probe_scheduled_rule_set_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-rule-set-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
