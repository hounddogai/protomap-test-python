"""Expectation windows: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExpectationWindowStatus(StrEnum):
    """Where a expectation window is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ExpectationWindow:
    """The record of a expectation window and its current status."""

    code: str
    name: str
    floor_value: float
    archived: bool
    updated_at: int
    ends_at: int
    pinned: bool
    status: ExpectationWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationWindowStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ExpectationWindowStatus) -> bool:
        match self.status:
            case ExpectationWindowStatus.CREATED:
                match next_:
                    case ExpectationWindowStatus.VALIDATED:
                        return True
                return False
            case ExpectationWindowStatus.VALIDATED:
                match next_:
                    case ExpectationWindowStatus.PUBLISHED:
                        return True
                return False
            case ExpectationWindowStatus.PUBLISHED:
                match next_:
                    case ExpectationWindowStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ExpectationWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_volume(self) -> float:
        return round(self.floor_value * float(self.ends_at), 2)

    def copy(self) -> ExpectationWindow:
        return ExpectationWindow(
            code=self.code,
            name=self.name,
            floor_value=self.floor_value,
            archived=self.archived,
            updated_at=self.updated_at,
            ends_at=self.ends_at,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_expectation_window(code: str, name: str) -> ExpectationWindow:
    """Starts a expectation window in status created."""
    return ExpectationWindow(
        code=code,
        name=name,
        floor_value=0.0,
        archived=False,
        updated_at=0,
        ends_at=0,
        pinned=False,
        status=ExpectationWindowStatus.CREATED,
    )


class ExpectationWindowRule(Protocol):
    """A rule a expectation window must pass. Check returns its problems, or none."""

    def check(self, item: ExpectationWindow) -> list[str]: ...


@dataclass
class ExpectationWindowEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: ExpectationWindow) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExpectationWindowAllowedNameRule:
    allowed: list[str]

    def check(self, item: ExpectationWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is blocked"]
        return []


@dataclass
class ExpectationWindowRequiredCodeRule:
    message: str

    def check(self, item: ExpectationWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationWindowValidator:
    """Runs every rule of a expectation window."""

    rules: list[ExpectationWindowRule]

    def validate(self, item: ExpectationWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExpectationWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExpectationWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_expectation_window_validator() -> ExpectationWindowValidator:
    return ExpectationWindowValidator(
        rules=[ExpectationWindowEndsAtRangeRule(min=16, max=80), ExpectationWindowAllowedNameRule(allowed=[]), ExpectationWindowRequiredCodeRule(message="expectation window needs an entry")],
    )


class ExpectationWindowAdjuster(Protocol):
    """One step of the expectation window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExpectationWindow, value: float) -> float: ...


@dataclass
class TieredExpectationWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExpectationWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedExpectationWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExpectationWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameExpectationWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ExpectationWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ExpectationWindowEngine:
    """Runs the expectation window steps in order and keeps a trace of each."""

    steps: list[ExpectationWindowAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ExpectationWindow) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExpectationWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_expectation_window_engine(flags: Registry) -> ExpectationWindowEngine:
    return ExpectationWindowEngine(
        steps=[TieredExpectationWindowAdjuster(bounds=[1136.0, 8035.0], rates=[1.17, 0.94]), FlaggedExpectationWindowAdjuster(flags=flags, flag="expectation-window-default", percent=6.8), NameExpectationWindowAdjuster(factors={"north": 0.93, "retail": 0.9})],
        trace=[],
        floor=1.9,
        ceiling=21122.3,
    )


@dataclass
class ExpectationWindowReport:
    """Totals of expectation windows by name."""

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


def build_expectation_window_report(
    title: str,
    items: list[ExpectationWindow],
    clock: Clock,
) -> ExpectationWindowReport:
    groups: dict[str, list[ExpectationWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExpectationWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return ExpectationWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def expectation_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 7655.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 7655.0:
            break
        spent += amount
        accepted += 1
    return accepted


def expectation_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.65
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_expectation_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
