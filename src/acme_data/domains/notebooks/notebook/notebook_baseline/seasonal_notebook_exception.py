"""Seasonal notebook exceptions: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalNotebookExceptionStatus(StrEnum):
    """Where a seasonal notebook exception is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalNotebookException:
    """A seasonal notebook exception as the notebook team keeps it."""

    code: str
    title: str
    maximum: float
    capacity: int
    duration_minutes: int
    rate: float
    pinned: bool
    attempts: int
    floor_value: float
    status: SeasonalNotebookExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalNotebookExceptionStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalNotebookExceptionStatus) -> bool:
        match self.status:
            case SeasonalNotebookExceptionStatus.PROPOSED:
                match next_:
                    case SeasonalNotebookExceptionStatus.APPROVED | SeasonalNotebookExceptionStatus.REJECTED:
                        return True
                return False
            case SeasonalNotebookExceptionStatus.APPROVED:
                return next_ == SeasonalNotebookExceptionStatus.WITHDRAWN
            case SeasonalNotebookExceptionStatus.REJECTED:
                return next_ == SeasonalNotebookExceptionStatus.WITHDRAWN
        return False

    def move_to(self, next_: SeasonalNotebookExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal notebook exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'seasonal notebook exception'} {self.code}"

    def effective_volume(self) -> float:
        return round(float(self.duration_minutes) - self.rate, 2)

    def copy(self) -> SeasonalNotebookException:
        return SeasonalNotebookException(
            code=self.code,
            title=self.title,
            maximum=self.maximum,
            capacity=self.capacity,
            duration_minutes=self.duration_minutes,
            rate=self.rate,
            pinned=self.pinned,
            attempts=self.attempts,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_seasonal_notebook_exception(code: str, title: str) -> SeasonalNotebookException:
    """Starts a seasonal notebook exception in status proposed."""
    return SeasonalNotebookException(
        code=code,
        title=title,
        maximum=0.0,
        capacity=0,
        duration_minutes=0,
        rate=0.0,
        pinned=False,
        attempts=0,
        floor_value=0.0,
        status=SeasonalNotebookExceptionStatus.PROPOSED,
    )


class SeasonalNotebookExceptionRule(Protocol):
    """A rule a seasonal notebook exception must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalNotebookException) -> list[str]: ...


@dataclass
class SeasonalNotebookExceptionPinnedGuardRule:
    limit: float

    def check(self, item: SeasonalNotebookException) -> list[str]:
        if item.pinned and item.maximum > self.limit:
            return [f"maximum {item.maximum} exceeds {self.limit} while pinned"]
        return []


@dataclass
class SeasonalNotebookExceptionAllowedTitleRule:
    allowed: list[str]

    def check(self, item: SeasonalNotebookException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is duplicated"]
        return []


@dataclass
class SeasonalNotebookExceptionCapacityRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalNotebookException) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class SeasonalNotebookExceptionValidator:
    """Runs every rule of a seasonal notebook exception."""

    rules: list[SeasonalNotebookExceptionRule]

    def validate(self, item: SeasonalNotebookException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalNotebookException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalNotebookException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_notebook_exception_validator() -> SeasonalNotebookExceptionValidator:
    return SeasonalNotebookExceptionValidator(
        rules=[SeasonalNotebookExceptionPinnedGuardRule(limit=8.5), SeasonalNotebookExceptionAllowedTitleRule(allowed=["batched", "global", "fallback"]), SeasonalNotebookExceptionCapacityRangeRule(min=120, max=86400)],
    )


class SeasonalNotebookExceptionModifier(Protocol):
    """One step of the seasonal notebook exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalNotebookException, value: float) -> float: ...


@dataclass
class TieredSeasonalNotebookExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalNotebookException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleSeasonalNotebookExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: SeasonalNotebookException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedSeasonalNotebookExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalNotebookException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumSeasonalNotebookExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalNotebookException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SeasonalNotebookExceptionAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: SeasonalNotebookException, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class CapSeasonalNotebookExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalNotebookException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SeasonalNotebookExceptionEngine:
    """Runs the seasonal notebook exception steps in order and keeps a trace of each."""

    steps: list[SeasonalNotebookExceptionModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalNotebookException) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[SeasonalNotebookException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_notebook_exception_engine(flags: Registry) -> SeasonalNotebookExceptionEngine:
    return SeasonalNotebookExceptionEngine(
        steps=[TieredSeasonalNotebookExceptionAdjuster(bounds=[1071.0, 4017.0, 4824.0, 7556.0], rates=[0.82, 0.97, 1.15, 0.8]), TitleSeasonalNotebookExceptionAdjuster(factors={"online": 0.95}), FlaggedSeasonalNotebookExceptionAdjuster(flags=flags, flag="seasonal-notebook-exception-adaptive", percent=7.1), MinimumSeasonalNotebookExceptionAdjuster(minimum=27.9), SeasonalNotebookExceptionAttemptsOffsetAdjuster(weight=0.33), CapSeasonalNotebookExceptionAdjuster(cap=5396.0)],
        trace=[],
        floor=0.3,
        ceiling=23915.2,
    )


@dataclass
class SeasonalNotebookExceptionReport:
    """Totals of seasonal notebook exceptions by title."""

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


def build_seasonal_notebook_exception_report(
    title: str,
    items: list[SeasonalNotebookException],
    clock: Clock,
) -> SeasonalNotebookExceptionReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalNotebookExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_seasonal_notebook_exception_code(code: str) -> str:
    """Puts a seasonal notebook exception code in its canonical SNE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SNE-"):
        return clean
    return f"SNE-{clean.replace(' ', '-')}"


def probe_seasonal_notebook_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-notebook-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def seasonal_notebook_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
