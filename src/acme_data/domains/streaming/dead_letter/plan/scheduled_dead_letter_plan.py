"""Scheduled dead letter plans: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledDeadLetterPlanStatus(StrEnum):
    """Where a scheduled dead letter plan is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduledDeadLetterPlan:
    """One scheduled dead letter plan, with what the planners need to act on it."""

    code: str
    title: str
    channel: str
    job_id: str
    attempts: int
    active: bool
    timezone: str
    bytes_scanned: int
    duration_minutes: int
    amount: float
    margin: float
    status: ScheduledDeadLetterPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledDeadLetterPlanStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduledDeadLetterPlanStatus) -> bool:
        match self.status:
            case ScheduledDeadLetterPlanStatus.PLANNED:
                match next_:
                    case ScheduledDeadLetterPlanStatus.COMPLETED | ScheduledDeadLetterPlanStatus.CANCELLED:
                        return True
                return False
            case ScheduledDeadLetterPlanStatus.SCHEDULED:
                return next_ == ScheduledDeadLetterPlanStatus.IN_PROGRESS or next_ == ScheduledDeadLetterPlanStatus.COMPLETED
            case ScheduledDeadLetterPlanStatus.IN_PROGRESS:
                match next_:
                    case ScheduledDeadLetterPlanStatus.COMPLETED:
                        return True
                return False
            case ScheduledDeadLetterPlanStatus.COMPLETED:
                match next_:
                    case ScheduledDeadLetterPlanStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledDeadLetterPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled dead letter plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'scheduled dead letter plan'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(float(self.attempts) - float(self.duration_minutes), 2)

    def copy(self) -> ScheduledDeadLetterPlan:
        return ScheduledDeadLetterPlan(
            code=self.code,
            title=self.title,
            channel=self.channel,
            job_id=self.job_id,
            attempts=self.attempts,
            active=self.active,
            timezone=self.timezone,
            bytes_scanned=self.bytes_scanned,
            duration_minutes=self.duration_minutes,
            amount=self.amount,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_scheduled_dead_letter_plan(code: str, title: str) -> ScheduledDeadLetterPlan:
    """Starts a scheduled dead letter plan in status planned."""
    return ScheduledDeadLetterPlan(
        code=code,
        title=title,
        channel="",
        job_id="",
        attempts=0,
        active=False,
        timezone="",
        bytes_scanned=0,
        duration_minutes=0,
        amount=0.0,
        margin=0.0,
        status=ScheduledDeadLetterPlanStatus.PLANNED,
    )


class ScheduledDeadLetterPlanRule(Protocol):
    """A rule a scheduled dead letter plan must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledDeadLetterPlan) -> list[str]: ...


@dataclass
class ScheduledDeadLetterPlanRequiredChannelRule:
    message: str

    def check(self, item: ScheduledDeadLetterPlan) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledDeadLetterPlanAmountRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledDeadLetterPlan) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledDeadLetterPlanCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledDeadLetterPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledDeadLetterPlanAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ScheduledDeadLetterPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class ScheduledDeadLetterPlanBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledDeadLetterPlan) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class ScheduledDeadLetterPlanRequiredTitleRule:
    message: str

    def check(self, item: ScheduledDeadLetterPlan) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledDeadLetterPlanValidator:
    """Runs every rule of a scheduled dead letter plan."""

    rules: list[ScheduledDeadLetterPlanRule]

    def validate(self, item: ScheduledDeadLetterPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledDeadLetterPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledDeadLetterPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_dead_letter_plan_validator() -> ScheduledDeadLetterPlanValidator:
    return ScheduledDeadLetterPlanValidator(
        rules=[ScheduledDeadLetterPlanRequiredChannelRule(message="scheduled dead letter plan needs an entry"), ScheduledDeadLetterPlanAmountRangeRule(min=7.7, max=4074.6), ScheduledDeadLetterPlanCodePrefixRule(prefix="REF"), ScheduledDeadLetterPlanAllowedCodeRule(allowed=["adaptive", "global"]), ScheduledDeadLetterPlanBytesScannedRangeRule(min=3600, max=86400), ScheduledDeadLetterPlanRequiredTitleRule(message="scheduled dead letter plan needs an entry")],
    )


class ScheduledDeadLetterPlanFactor(Protocol):
    """One step of the scheduled dead letter plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledDeadLetterPlan, value: float) -> float: ...


@dataclass
class PercentScheduledDeadLetterPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledDeadLetterPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredScheduledDeadLetterPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledDeadLetterPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ChannelScheduledDeadLetterPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: ScheduledDeadLetterPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingScheduledDeadLetterPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledDeadLetterPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapScheduledDeadLetterPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledDeadLetterPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ScheduledDeadLetterPlanEngine:
    """Runs the scheduled dead letter plan steps in order and keeps a trace of each."""

    steps: list[ScheduledDeadLetterPlanFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledDeadLetterPlan) -> float:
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

    def evaluate_all(self, items: list[ScheduledDeadLetterPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_dead_letter_plan_engine() -> ScheduledDeadLetterPlanEngine:
    return ScheduledDeadLetterPlanEngine(
        steps=[PercentScheduledDeadLetterPlanAdjuster(percent=-19.1), TieredScheduledDeadLetterPlanAdjuster(bounds=[1577.0, 8224.0], rates=[0.85, 1.05]), ChannelScheduledDeadLetterPlanAdjuster(factors={"east": 1.14}), RoundingScheduledDeadLetterPlanAdjuster(step=0.25), CapScheduledDeadLetterPlanAdjuster(cap=27281.0)],
        trace=[],
        floor=3.6,
        ceiling=17385.9,
    )


@dataclass
class ScheduledDeadLetterPlanReport:
    """Totals of scheduled dead letter plans by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_scheduled_dead_letter_plan_report(
    title: str,
    items: list[ScheduledDeadLetterPlan],
    clock: Clock,
) -> ScheduledDeadLetterPlanReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledDeadLetterPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_dead_letter_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.74
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_scheduled_dead_letter_plan(score: float) -> str:
    """Names the band a scheduled dead letter plan score falls in."""
    if score < 41.5:
        return "critical"
    if score < 62.1:
        return "medium"
    if score < 72.9:
        return "watch"
    if score < 98.3:
        return "minimal"
    return "low"


def merge_scheduled_dead_letter_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
