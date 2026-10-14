"""Backfill schedules: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BackfillScheduleStatus(StrEnum):
    """Where a backfill schedule is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class BackfillSchedule:
    """The record of a backfill schedule and its current status."""

    code: str
    label: str
    version: int
    feature_name: str
    country: str
    model_id: str
    region: str
    budget: float
    contact_email: str
    status: BackfillScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillScheduleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: BackfillScheduleStatus) -> bool:
        match self.status:
            case BackfillScheduleStatus.REQUESTED:
                return next_ == BackfillScheduleStatus.GRANTED or next_ == BackfillScheduleStatus.REVOKED
            case BackfillScheduleStatus.GRANTED:
                return next_ == BackfillScheduleStatus.EXPIRED
            case BackfillScheduleStatus.REVOKED:
                return next_ == BackfillScheduleStatus.EXPIRED
        return False

    def move_to(self, next_: BackfillScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_value(self) -> float:
        return round(float(self.version) - self.budget, 2)

    def copy(self) -> BackfillSchedule:
        return BackfillSchedule(
            code=self.code,
            label=self.label,
            version=self.version,
            feature_name=self.feature_name,
            country=self.country,
            model_id=self.model_id,
            region=self.region,
            budget=self.budget,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_backfill_schedule(code: str, label: str) -> BackfillSchedule:
    """Starts a backfill schedule in status requested."""
    return BackfillSchedule(
        code=code,
        label=label,
        version=0,
        feature_name="",
        country="",
        model_id="",
        region="",
        budget=0.0,
        contact_email="",
        status=BackfillScheduleStatus.REQUESTED,
    )


class BackfillScheduleRule(Protocol):
    """A rule a backfill schedule must pass. Check returns its problems, or none."""

    def check(self, item: BackfillSchedule) -> list[str]: ...


@dataclass
class BackfillScheduleLabelLengthRule:
    max_length: int

    def check(self, item: BackfillSchedule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillScheduleBudgetRangeRule:
    min: float
    max: float

    def check(self, item: BackfillSchedule) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class BackfillScheduleRequiredCodeRule:
    message: str

    def check(self, item: BackfillSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillScheduleRequiredLabelRule:
    message: str

    def check(self, item: BackfillSchedule) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillScheduleCodeLengthRule:
    max_length: int

    def check(self, item: BackfillSchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillScheduleRequiredCountryRule:
    message: str

    def check(self, item: BackfillSchedule) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillScheduleValidator:
    """Runs every rule of a backfill schedule."""

    rules: list[BackfillScheduleRule]

    def validate(self, item: BackfillSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BackfillSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BackfillSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_backfill_schedule_validator() -> BackfillScheduleValidator:
    return BackfillScheduleValidator(
        rules=[BackfillScheduleLabelLengthRule(max_length=16), BackfillScheduleBudgetRangeRule(min=8.1, max=1049.6), BackfillScheduleRequiredCodeRule(message="backfill schedule needs a value"), BackfillScheduleRequiredLabelRule(message="backfill schedule needs a value"), BackfillScheduleCodeLengthRule(max_length=1000), BackfillScheduleRequiredCountryRule(message="backfill schedule needs a value")],
    )


class BackfillScheduleStep(Protocol):
    """One step of the backfill schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BackfillSchedule, value: float) -> float: ...


@dataclass
class BackfillScheduleBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: BackfillSchedule, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class PercentBackfillScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BackfillSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingBackfillScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BackfillSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CountryBackfillScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: BackfillSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedBackfillScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BackfillSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapBackfillScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BackfillSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class BackfillScheduleEngine:
    """Runs the backfill schedule steps in order and keeps a trace of each."""

    steps: list[BackfillScheduleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BackfillSchedule) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[BackfillSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_backfill_schedule_engine(flags: Registry) -> BackfillScheduleEngine:
    return BackfillScheduleEngine(
        steps=[BackfillScheduleBudgetOffsetAdjuster(weight=1.01), PercentBackfillScheduleAdjuster(percent=23.9), RoundingBackfillScheduleAdjuster(step=1.0), CountryBackfillScheduleAdjuster(factors={"east": 1.36, "south": 1.07, "central": 0.98}), FlaggedBackfillScheduleAdjuster(flags=flags, flag="backfill-schedule-manual", percent=-6.5), CapBackfillScheduleAdjuster(cap=22494.0)],
        trace=[],
        floor=4.7,
        ceiling=88878.1,
    )


@dataclass
class BackfillScheduleReport:
    """Totals of backfill schedules by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_backfill_schedule_report(
    title: str,
    items: list[BackfillSchedule],
    clock: Clock,
) -> BackfillScheduleReport:
    groups: dict[str, list[BackfillSchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BackfillSchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return BackfillScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def backfill_schedule_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_backfill_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("backfill-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def backfill_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600
