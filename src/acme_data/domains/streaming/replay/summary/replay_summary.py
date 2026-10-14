"""Replay summaries: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ReplaySummaryStatus(StrEnum):
    """Where a replay summary is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ReplaySummary:
    """The record of a replay summary and its current status."""

    code: str
    title: str
    grace_days: int
    timezone: str
    archived: bool
    margin: float
    quantity: int
    status: ReplaySummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplaySummaryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ReplaySummaryStatus) -> bool:
        match self.status:
            case ReplaySummaryStatus.DRAFT:
                match next_:
                    case ReplaySummaryStatus.ACTIVE | ReplaySummaryStatus.SUSPENDED:
                        return True
                return False
            case ReplaySummaryStatus.PENDING:
                return next_ == ReplaySummaryStatus.ACTIVE or next_ == ReplaySummaryStatus.SUSPENDED
            case ReplaySummaryStatus.ACTIVE:
                match next_:
                    case ReplaySummaryStatus.SUSPENDED:
                        return True
                return False
            case ReplaySummaryStatus.SUSPENDED:
                return next_ == ReplaySummaryStatus.CLOSED
        return False

    def move_to(self, next_: ReplaySummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'replay summary'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.grace_days) + float(self.quantity), 2)

    def copy(self) -> ReplaySummary:
        return ReplaySummary(
            code=self.code,
            title=self.title,
            grace_days=self.grace_days,
            timezone=self.timezone,
            archived=self.archived,
            margin=self.margin,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_replay_summary(code: str, title: str) -> ReplaySummary:
    """Starts a replay summary in status draft."""
    return ReplaySummary(
        code=code,
        title=title,
        grace_days=0,
        timezone="",
        archived=False,
        margin=0.0,
        quantity=0,
        status=ReplaySummaryStatus.DRAFT,
    )


class ReplaySummaryRule(Protocol):
    """A rule a replay summary must pass. Check returns its problems, or none."""

    def check(self, item: ReplaySummary) -> list[str]: ...


@dataclass
class ReplaySummaryMarginRangeRule:
    min: float
    max: float

    def check(self, item: ReplaySummary) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class ReplaySummaryRequiredTimezoneRule:
    message: str

    def check(self, item: ReplaySummary) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplaySummaryTitleLengthRule:
    max_length: int

    def check(self, item: ReplaySummary) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplaySummaryValidator:
    """Runs every rule of a replay summary."""

    rules: list[ReplaySummaryRule]

    def validate(self, item: ReplaySummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ReplaySummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ReplaySummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_replay_summary_validator() -> ReplaySummaryValidator:
    return ReplaySummaryValidator(
        rules=[ReplaySummaryMarginRangeRule(min=3.3, max=3163.4), ReplaySummaryRequiredTimezoneRule(message="replay summary needs this field"), ReplaySummaryTitleLengthRule(max_length=1000)],
    )


class ReplaySummaryStep(Protocol):
    """One step of the replay summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ReplaySummary, value: float) -> float: ...


@dataclass
class FlaggedReplaySummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ReplaySummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentReplaySummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ReplaySummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumReplaySummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ReplaySummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ReplaySummaryGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: ReplaySummary, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class TitleReplaySummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ReplaySummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredReplaySummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ReplaySummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ReplaySummaryEngine:
    """Runs the replay summary steps in order and keeps a trace of each."""

    steps: list[ReplaySummaryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ReplaySummary) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ReplaySummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_replay_summary_engine(flags: Registry) -> ReplaySummaryEngine:
    return ReplaySummaryEngine(
        steps=[FlaggedReplaySummaryAdjuster(flags=flags, flag="replay-summary-fallback", percent=2.5), PercentReplaySummaryAdjuster(percent=-16.9), MinimumReplaySummaryAdjuster(minimum=19.9), ReplaySummaryGraceDaysOffsetAdjuster(weight=1.3), TitleReplaySummaryAdjuster(factors={"central": 0.96, "west": 1.12, "north": 1.27}), TieredReplaySummaryAdjuster(bounds=[1311.0, 6558.0, 8669.0], rates=[1.1, 0.91, 1.2])],
        trace=[],
        floor=1.1,
        ceiling=57620.2,
    )


@dataclass
class ReplaySummaryReport:
    """Totals of replay summaries by title."""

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


def build_replay_summary_report(title: str, items: list[ReplaySummary], clock: Clock) -> ReplaySummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return ReplaySummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_replay_summary(score: float) -> str:
    """Names the band a replay summary score falls in."""
    if score < 33.8:
        return "high"
    if score < 61.7:
        return "low"
    if score < 75.9:
        return "elevated"
    if score < 94.8:
        return "minimal"
    return "watch"


def merge_replay_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
