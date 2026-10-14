"""Rolling cell run windows: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class RollingCellRunWindowStatus(StrEnum):
    """Where a rolling cell run window is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RollingCellRunWindow:
    """The record of a rolling cell run window and its current status."""

    code: str
    name: str
    column: str
    freshness_hours: int
    approved: bool
    country: str
    batch_size: int
    null_ratio: float
    reviewer: str
    partition: str
    retries: int
    status: RollingCellRunWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingCellRunWindowStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RollingCellRunWindowStatus) -> bool:
        match self.status:
            case RollingCellRunWindowStatus.CREATED:
                return next_ == RollingCellRunWindowStatus.PUBLISHED or next_ == RollingCellRunWindowStatus.RETIRED
            case RollingCellRunWindowStatus.VALIDATED:
                return next_ == RollingCellRunWindowStatus.PUBLISHED or next_ == RollingCellRunWindowStatus.RETIRED
            case RollingCellRunWindowStatus.PUBLISHED:
                match next_:
                    case RollingCellRunWindowStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingCellRunWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling cell run window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_exposure(self) -> float:
        return round(float(self.freshness_hours) + float(self.retries), 2)

    def copy(self) -> RollingCellRunWindow:
        return RollingCellRunWindow(
            code=self.code,
            name=self.name,
            column=self.column,
            freshness_hours=self.freshness_hours,
            approved=self.approved,
            country=self.country,
            batch_size=self.batch_size,
            null_ratio=self.null_ratio,
            reviewer=self.reviewer,
            partition=self.partition,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_rolling_cell_run_window(code: str, name: str) -> RollingCellRunWindow:
    """Starts a rolling cell run window in status created."""
    return RollingCellRunWindow(
        code=code,
        name=name,
        column="",
        freshness_hours=0,
        approved=False,
        country="",
        batch_size=0,
        null_ratio=0.0,
        reviewer="",
        partition="",
        retries=0,
        status=RollingCellRunWindowStatus.CREATED,
    )


class RollingCellRunWindowRule(Protocol):
    """A rule a rolling cell run window must pass. Check returns its problems, or none."""

    def check(self, item: RollingCellRunWindow) -> list[str]: ...


@dataclass
class RollingCellRunWindowColumnLengthRule:
    max_length: int

    def check(self, item: RollingCellRunWindow) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingCellRunWindowNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: RollingCellRunWindow) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class RollingCellRunWindowCodePrefixRule:
    prefix: str

    def check(self, item: RollingCellRunWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingCellRunWindowApprovedGuardRule:
    limit: int

    def check(self, item: RollingCellRunWindow) -> list[str]:
        if item.approved and item.freshness_hours > self.limit:
            return [f"freshness hours {item.freshness_hours} exceeds {self.limit} while approved"]
        return []


@dataclass
class RollingCellRunWindowRequiredCountryRule:
    message: str

    def check(self, item: RollingCellRunWindow) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingCellRunWindowValidator:
    """Runs every rule of a rolling cell run window."""

    rules: list[RollingCellRunWindowRule]

    def validate(self, item: RollingCellRunWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingCellRunWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingCellRunWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_cell_run_window_validator() -> RollingCellRunWindowValidator:
    return RollingCellRunWindowValidator(
        rules=[RollingCellRunWindowColumnLengthRule(max_length=64), RollingCellRunWindowNullRatioRangeRule(min=7.5, max=1408.9), RollingCellRunWindowCodePrefixRule(prefix="ACM"), RollingCellRunWindowApprovedGuardRule(limit=1000), RollingCellRunWindowRequiredCountryRule(message="rolling cell run window needs an entry")],
    )


class RollingCellRunWindowStep(Protocol):
    """One step of the rolling cell run window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingCellRunWindow, value: float) -> float: ...


@dataclass
class CountryRollingCellRunWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: RollingCellRunWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumRollingCellRunWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingCellRunWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentRollingCellRunWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingCellRunWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRollingCellRunWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingCellRunWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedRollingCellRunWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingCellRunWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingCellRunWindowEngine:
    """Runs the rolling cell run window steps in order and keeps a trace of each."""

    steps: list[RollingCellRunWindowStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollingCellRunWindow) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingCellRunWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rolling_cell_run_window_engine(flags: Registry) -> RollingCellRunWindowEngine:
    return RollingCellRunWindowEngine(
        steps=[CountryRollingCellRunWindowAdjuster(factors={"north": 1.02, "west": 0.72}), MinimumRollingCellRunWindowAdjuster(minimum=0.3), PercentRollingCellRunWindowAdjuster(percent=18.8), RoundingRollingCellRunWindowAdjuster(step=0.1), FlaggedRollingCellRunWindowAdjuster(flags=flags, flag="rolling-cell-run-window-pending", percent=-1.1)],
        trace=[],
        floor=0.2,
        ceiling=22841.6,
    )


def rolling_cell_run_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_rolling_cell_run_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rolling_cell_run_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
