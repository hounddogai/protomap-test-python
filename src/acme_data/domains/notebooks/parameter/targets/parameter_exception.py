"""Parameter exceptions: the record, its validation rules, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.ledger.global_notebook_baseline import (
    GlobalNotebookBaseline,
    classify_global_notebook_baseline,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ParameterExceptionStatus(StrEnum):
    """Where a parameter exception is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ParameterException:
    """A parameter exception as the parameter team keeps it."""

    code: str
    title: str
    ceiling: float
    revision: int
    capacity: int
    status: ParameterExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterExceptionStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ParameterExceptionStatus) -> bool:
        match self.status:
            case ParameterExceptionStatus.NEW:
                match next_:
                    case ParameterExceptionStatus.RUNNING | ParameterExceptionStatus.DONE:
                        return True
                return False
            case ParameterExceptionStatus.QUEUED:
                return next_ == ParameterExceptionStatus.RUNNING
            case ParameterExceptionStatus.RUNNING:
                return next_ == ParameterExceptionStatus.FAILED
            case ParameterExceptionStatus.DONE:
                return next_ == ParameterExceptionStatus.FAILED
        return False

    def move_to(self, next_: ParameterExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'parameter exception'} {self.code}"

    def net_total(self) -> float:
        return round(self.ceiling + float(self.revision), 2)

    def copy(self) -> ParameterException:
        return ParameterException(
            code=self.code,
            title=self.title,
            ceiling=self.ceiling,
            revision=self.revision,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_parameter_exception(code: str, title: str) -> ParameterException:
    """Starts a parameter exception in status new."""
    return ParameterException(
        code=code,
        title=title,
        ceiling=0.0,
        revision=0,
        capacity=0,
        status=ParameterExceptionStatus.NEW,
    )


class ParameterExceptionRule(Protocol):
    """A rule a parameter exception must pass. Check returns its problems, or none."""

    def check(self, item: ParameterException) -> list[str]: ...


@dataclass
class ParameterExceptionCeilingRangeRule:
    min: float
    max: float

    def check(self, item: ParameterException) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ParameterExceptionCapacityRangeRule:
    min: int
    max: int

    def check(self, item: ParameterException) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ParameterExceptionRequiredTitleRule:
    message: str

    def check(self, item: ParameterException) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterExceptionAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ParameterException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class ParameterExceptionCodePrefixRule:
    prefix: str

    def check(self, item: ParameterException) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ParameterExceptionValidator:
    """Runs every rule of a parameter exception."""

    rules: list[ParameterExceptionRule]

    def validate(self, item: ParameterException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ParameterException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ParameterException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_parameter_exception_validator() -> ParameterExceptionValidator:
    return ParameterExceptionValidator(
        rules=[ParameterExceptionCeilingRangeRule(min=8.8, max=2981.7), ParameterExceptionCapacityRangeRule(min=64, max=120), ParameterExceptionRequiredTitleRule(message="parameter exception needs an entry"), ParameterExceptionAllowedCodeRule(allowed=[]), ParameterExceptionCodePrefixRule(prefix="OPS")],
    )


class ParameterExceptionAdjuster(Protocol):
    """One step of the parameter exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ParameterException, value: float) -> float: ...


@dataclass
class MinimumParameterExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ParameterException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapParameterExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ParameterException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingParameterExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ParameterException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ParameterExceptionCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: ParameterException, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class TitleParameterExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ParameterException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ParameterExceptionEngine:
    """Runs the parameter exception steps in order and keeps a trace of each."""

    steps: list[ParameterExceptionAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ParameterException) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[ParameterException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_parameter_exception_engine() -> ParameterExceptionEngine:
    return ParameterExceptionEngine(
        steps=[MinimumParameterExceptionAdjuster(minimum=28.1), CapParameterExceptionAdjuster(cap=35848.0), RoundingParameterExceptionAdjuster(step=0.1), ParameterExceptionCeilingOffsetAdjuster(weight=1.28), TitleParameterExceptionAdjuster(factors={"online": 1.04, "retail": 0.78, "north": 0.73})],
        trace=[],
        floor=0.8,
        ceiling=74039.2,
    )


@dataclass
class ParameterExceptionView:
    """How screens and exports show a parameter exception."""

    code: str
    title_text: str
    ceiling: str
    revision: str
    capacity: str
    status_label: str


def to_parameter_exception_view(item: ParameterException) -> ParameterExceptionView:
    return ParameterExceptionView(
        code=item.code,
        title_text=item.title,
        ceiling=format(item.ceiling, ".2f"),
        revision=str(item.revision),
        capacity=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_parameter_exception_views(items: list[ParameterException]) -> list[ParameterExceptionView]:
    views: list[ParameterExceptionView] = []
    for item in items:
        views.append(to_parameter_exception_view(item))
    return views


def sum_parameter_exception_view(view: ParameterExceptionView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_revision = int(view.revision)
    parsed_capacity = int(view.capacity)
    return parsed_ceiling + float(parsed_revision) + float(parsed_capacity)


@dataclass
class ParameterExceptionReport:
    """Totals of parameter exceptions by title."""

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


def build_parameter_exception_report(
    title: str,
    items: list[ParameterException],
    clock: Clock,
) -> ParameterExceptionReport:
    groups: dict[str, list[ParameterException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ParameterException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return ParameterExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def parameter_exception_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_parameter_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_global_notebook_baselines_for_exception(items: list[GlobalNotebookBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_parameter_exceptions_from_baseline(items: list[GlobalNotebookBaseline]) -> list[ParameterException]:
    out: list[ParameterException] = []
    for item in items:
        derived = new_parameter_exception(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def classify_parameter_exception(item: ParameterException) -> str:
    return classify_global_notebook_baseline(item.net_total())
