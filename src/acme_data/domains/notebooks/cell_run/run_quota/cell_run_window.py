"""Cell run windows: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CellRunWindowStatus(StrEnum):
    """Where a cell run window is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CellRunWindow:
    """One cell run window, with what the planners need to act on it."""

    code: str
    title: str
    attributes: dict[str, str]
    quantity: int
    sample_rate: float
    status: CellRunWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunWindowStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CellRunWindowStatus) -> bool:
        match self.status:
            case CellRunWindowStatus.PLANNED:
                return next_ == CellRunWindowStatus.COMPLETED
            case CellRunWindowStatus.SCHEDULED:
                return next_ == CellRunWindowStatus.IN_PROGRESS or next_ == CellRunWindowStatus.COMPLETED
            case CellRunWindowStatus.IN_PROGRESS:
                match next_:
                    case CellRunWindowStatus.COMPLETED:
                        return True
                return False
            case CellRunWindowStatus.COMPLETED:
                return next_ == CellRunWindowStatus.CANCELLED
        return False

    def move_to(self, next_: CellRunWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_value(self) -> float:
        return round(self.sample_rate - float(self.quantity), 2)

    def copy(self) -> CellRunWindow:
        return CellRunWindow(
            code=self.code,
            title=self.title,
            attributes=self.attributes,
            quantity=self.quantity,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_cell_run_window(code: str, title: str) -> CellRunWindow:
    """Starts a cell run window in status planned."""
    return CellRunWindow(
        code=code,
        title=title,
        attributes={},
        quantity=0,
        sample_rate=0.0,
        status=CellRunWindowStatus.PLANNED,
    )


class CellRunWindowRule(Protocol):
    """A rule a cell run window must pass. Check returns its problems, or none."""

    def check(self, item: CellRunWindow) -> list[str]: ...


@dataclass
class CellRunWindowCodeLengthRule:
    max_length: int

    def check(self, item: CellRunWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunWindowRequiredTitleRule:
    message: str

    def check(self, item: CellRunWindow) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunWindowQuantityRangeRule:
    min: int
    max: int

    def check(self, item: CellRunWindow) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class CellRunWindowValidator:
    """Runs every rule of a cell run window."""

    rules: list[CellRunWindowRule]

    def validate(self, item: CellRunWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CellRunWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CellRunWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cell_run_window_validator() -> CellRunWindowValidator:
    return CellRunWindowValidator(
        rules=[CellRunWindowCodeLengthRule(max_length=120), CellRunWindowRequiredTitleRule(message="cell run window needs this field"), CellRunWindowQuantityRangeRule(min=80, max=1000)],
    )


class CellRunWindowModifier(Protocol):
    """One step of the cell run window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CellRunWindow, value: float) -> float: ...


@dataclass
class TitleCellRunWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: CellRunWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumCellRunWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CellRunWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedCellRunWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CellRunWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentCellRunWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CellRunWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCellRunWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CellRunWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CellRunWindowEngine:
    """Runs the cell run window steps in order and keeps a trace of each."""

    steps: list[CellRunWindowModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CellRunWindow) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CellRunWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_cell_run_window_engine(flags: Registry) -> CellRunWindowEngine:
    return CellRunWindowEngine(
        steps=[TitleCellRunWindowAdjuster(factors={"retail": 1.32, "central": 1.21, "west": 0.76}), MinimumCellRunWindowAdjuster(minimum=41.5), FlaggedCellRunWindowAdjuster(flags=flags, flag="cell-run-window-rolling", percent=0.8), PercentCellRunWindowAdjuster(percent=-19.1), TieredCellRunWindowAdjuster(bounds=[2851.0, 3700.0, 9202.0, 9361.0], rates=[1.03, 1.05, 0.91, 1.07])],
        trace=[],
        floor=2.4,
        ceiling=48490.3,
    )


@dataclass
class CellRunWindowView:
    """How screens and exports show a cell run window."""

    code: str
    title: str
    quantity: str
    sample_rate: str
    status_label: str


def to_cell_run_window_view(item: CellRunWindow) -> CellRunWindowView:
    return CellRunWindowView(
        code=truncate(item.code, 80),
        title=item.title,
        quantity=str(item.quantity),
        sample_rate=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_cell_run_window_views(items: list[CellRunWindow]) -> list[CellRunWindowView]:
    views: list[CellRunWindowView] = []
    for item in items:
        views.append(to_cell_run_window_view(item))
    return views


def sum_cell_run_window_view(view: CellRunWindowView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_quantity) + parsed_sample_rate


@dataclass
class CellRunWindowReport:
    """Totals of cell run windows by title."""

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


def build_cell_run_window_report(title: str, items: list[CellRunWindow], clock: Clock) -> CellRunWindowReport:
    groups: dict[str, list[CellRunWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CellRunWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return CellRunWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def cell_run_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.94
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def cell_run_window_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
