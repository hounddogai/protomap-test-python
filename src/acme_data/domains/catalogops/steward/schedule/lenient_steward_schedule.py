"""Lenient steward schedules: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientStewardScheduleStatus(StrEnum):
    """Where a lenient steward schedule is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LenientStewardSchedule:
    """A lenient steward schedule. Its code is unique within a tenant."""

    code: str
    name: str
    accuracy: float
    maximum: float
    duration_minutes: int
    partition: str
    phone: str
    job_id: str
    freshness_hours: int
    grace_days: int
    status: LenientStewardScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientStewardScheduleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LenientStewardScheduleStatus) -> bool:
        match self.status:
            case LenientStewardScheduleStatus.IDLE:
                match next_:
                    case LenientStewardScheduleStatus.DRAINING:
                        return True
                return False
            case LenientStewardScheduleStatus.WARMING:
                return next_ == LenientStewardScheduleStatus.STOPPED
            case LenientStewardScheduleStatus.READY:
                return next_ == LenientStewardScheduleStatus.DRAINING
            case LenientStewardScheduleStatus.DRAINING:
                match next_:
                    case LenientStewardScheduleStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientStewardScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient steward schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_volume(self) -> float:
        return round(self.accuracy - self.maximum, 2)

    def copy(self) -> LenientStewardSchedule:
        return LenientStewardSchedule(
            code=self.code,
            name=self.name,
            accuracy=self.accuracy,
            maximum=self.maximum,
            duration_minutes=self.duration_minutes,
            partition=self.partition,
            phone=self.phone,
            job_id=self.job_id,
            freshness_hours=self.freshness_hours,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_lenient_steward_schedule(code: str, name: str) -> LenientStewardSchedule:
    """Starts a lenient steward schedule in status idle."""
    return LenientStewardSchedule(
        code=code,
        name=name,
        accuracy=0.0,
        maximum=0.0,
        duration_minutes=0,
        partition="",
        phone="",
        job_id="",
        freshness_hours=0,
        grace_days=0,
        status=LenientStewardScheduleStatus.IDLE,
    )


class LenientStewardScheduleRule(Protocol):
    """A rule a lenient steward schedule must pass. Check returns its problems, or none."""

    def check(self, item: LenientStewardSchedule) -> list[str]: ...


@dataclass
class LenientStewardScheduleRequiredCodeRule:
    message: str

    def check(self, item: LenientStewardSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientStewardScheduleRequiredNameRule:
    message: str

    def check(self, item: LenientStewardSchedule) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientStewardScheduleNameLengthRule:
    max_length: int

    def check(self, item: LenientStewardSchedule) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientStewardScheduleValidator:
    """Runs every rule of a lenient steward schedule."""

    rules: list[LenientStewardScheduleRule]

    def validate(self, item: LenientStewardSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientStewardSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientStewardSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_steward_schedule_validator() -> LenientStewardScheduleValidator:
    return LenientStewardScheduleValidator(
        rules=[LenientStewardScheduleRequiredCodeRule(message="lenient steward schedule needs an entry"), LenientStewardScheduleRequiredNameRule(message="lenient steward schedule needs a value"), LenientStewardScheduleNameLengthRule(max_length=1000)],
    )


@dataclass
class LenientStewardScheduleReport:
    """Totals of lenient steward schedules by name."""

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


def build_lenient_steward_schedule_report(
    title: str,
    items: list[LenientStewardSchedule],
    clock: Clock,
) -> LenientStewardScheduleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return LenientStewardScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_lenient_steward_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-steward-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_steward_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
