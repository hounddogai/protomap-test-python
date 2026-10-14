"""View windows: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ViewWindowStatus(StrEnum):
    """Where a view window is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ViewWindow:
    """A view window. Its code is unique within a tenant."""

    code: str
    title: str
    budget: float
    capacity: int
    freshness_hours: int
    dataset_id: str
    amount: float
    status: ViewWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewWindowStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ViewWindowStatus) -> bool:
        match self.status:
            case ViewWindowStatus.PROPOSED:
                match next_:
                    case ViewWindowStatus.APPROVED | ViewWindowStatus.REJECTED:
                        return True
                return False
            case ViewWindowStatus.APPROVED:
                match next_:
                    case ViewWindowStatus.REJECTED:
                        return True
                return False
            case ViewWindowStatus.REJECTED:
                return next_ == ViewWindowStatus.WITHDRAWN
        return False

    def move_to(self, next_: ViewWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'view window'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.amount - float(self.freshness_hours), 2)

    def copy(self) -> ViewWindow:
        return ViewWindow(
            code=self.code,
            title=self.title,
            budget=self.budget,
            capacity=self.capacity,
            freshness_hours=self.freshness_hours,
            dataset_id=self.dataset_id,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_view_window(code: str, title: str) -> ViewWindow:
    """Starts a view window in status proposed."""
    return ViewWindow(
        code=code,
        title=title,
        budget=0.0,
        capacity=0,
        freshness_hours=0,
        dataset_id="",
        amount=0.0,
        status=ViewWindowStatus.PROPOSED,
    )


class ViewWindowRule(Protocol):
    """A rule a view window must pass. Check returns its problems, or none."""

    def check(self, item: ViewWindow) -> list[str]: ...


@dataclass
class ViewWindowCodeLengthRule:
    max_length: int

    def check(self, item: ViewWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewWindowRequiredTitleRule:
    message: str

    def check(self, item: ViewWindow) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewWindowCapacityRangeRule:
    min: int
    max: int

    def check(self, item: ViewWindow) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ViewWindowCodePrefixRule:
    prefix: str

    def check(self, item: ViewWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ViewWindowFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: ViewWindow) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class ViewWindowValidator:
    """Runs every rule of a view window."""

    rules: list[ViewWindowRule]

    def validate(self, item: ViewWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ViewWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ViewWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_view_window_validator() -> ViewWindowValidator:
    return ViewWindowValidator(
        rules=[ViewWindowCodeLengthRule(max_length=86400), ViewWindowRequiredTitleRule(message="view window needs this field"), ViewWindowCapacityRangeRule(min=1000, max=1000), ViewWindowCodePrefixRule(prefix="OPS"), ViewWindowFreshnessHoursRangeRule(min=64, max=64)],
    )


class ViewWindowStep(Protocol):
    """One step of the view window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ViewWindow, value: float) -> float: ...


@dataclass
class ViewWindowCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: ViewWindow, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class RoundingViewWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ViewWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleViewWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ViewWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumViewWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ViewWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredViewWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ViewWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ViewWindowEngine:
    """Runs the view window steps in order and keeps a trace of each."""

    steps: list[ViewWindowStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ViewWindow) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[ViewWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_view_window_engine() -> ViewWindowEngine:
    return ViewWindowEngine(
        steps=[ViewWindowCapacityOffsetAdjuster(weight=1.89), RoundingViewWindowAdjuster(step=1.0), TitleViewWindowAdjuster(factors={"central": 1.39}), MinimumViewWindowAdjuster(minimum=29.0), TieredViewWindowAdjuster(bounds=[2778.0, 5401.0, 6491.0, 8793.0], rates=[0.85, 0.99, 1.09, 0.95])],
        trace=[],
        floor=0.8,
        ceiling=4791.4,
    )


@dataclass
class ViewWindowView:
    """How screens and exports show a view window."""

    code: str
    title_text: str
    budget: str
    capacity_text: str
    freshness_hours: str
    dataset_id: str
    amount: str
    status_label: str


def to_view_window_view(item: ViewWindow) -> ViewWindowView:
    return ViewWindowView(
        code=item.code,
        title_text=truncate(item.title, 40),
        budget=format(item.budget, ".2f"),
        capacity_text=str(item.capacity),
        freshness_hours=str(item.freshness_hours),
        dataset_id=item.dataset_id,
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_view_window_views(items: list[ViewWindow]) -> list[ViewWindowView]:
    views: list[ViewWindowView] = []
    for item in items:
        views.append(to_view_window_view(item))
    return views


def sum_view_window_view(view: ViewWindowView) -> float:
    parsed_budget = float(view.budget)
    parsed_capacity = int(view.capacity_text)
    parsed_freshness_hours = int(view.freshness_hours)
    return parsed_budget + float(parsed_capacity) + float(parsed_freshness_hours)


@dataclass
class ViewWindowReport:
    """Totals of view windows by title."""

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


def build_view_window_report(title: str, items: list[ViewWindow], clock: Clock) -> ViewWindowReport:
    groups: dict[str, list[ViewWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ViewWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return ViewWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def view_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 70953.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 70953.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_view_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def view_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.71
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def view_window_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
