"""Query plan schedules: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class QueryPlanScheduleStatus(StrEnum):
    """Where a query plan schedule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class QueryPlanSchedule:
    """The record of a query plan schedule and its current status."""

    code: str
    label: str
    limit: int
    revision: int
    owner_team: str
    bytes_scanned: int
    timezone: str
    phone: str
    locale: str
    status: QueryPlanScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanScheduleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanScheduleStatus) -> bool:
        match self.status:
            case QueryPlanScheduleStatus.OPEN:
                return next_ == QueryPlanScheduleStatus.REOPENED or next_ == QueryPlanScheduleStatus.ARCHIVED
            case QueryPlanScheduleStatus.IN_REVIEW:
                return next_ == QueryPlanScheduleStatus.REOPENED
            case QueryPlanScheduleStatus.RESOLVED:
                return next_ == QueryPlanScheduleStatus.ARCHIVED
            case QueryPlanScheduleStatus.REOPENED:
                match next_:
                    case QueryPlanScheduleStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: QueryPlanScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_value(self) -> float:
        return round(float(self.bytes_scanned) * float(self.revision), 2)

    def copy(self) -> QueryPlanSchedule:
        return QueryPlanSchedule(
            code=self.code,
            label=self.label,
            limit=self.limit,
            revision=self.revision,
            owner_team=self.owner_team,
            bytes_scanned=self.bytes_scanned,
            timezone=self.timezone,
            phone=self.phone,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_query_plan_schedule(code: str, label: str) -> QueryPlanSchedule:
    """Starts a query plan schedule in status open."""
    return QueryPlanSchedule(
        code=code,
        label=label,
        limit=0,
        revision=0,
        owner_team="",
        bytes_scanned=0,
        timezone="",
        phone="",
        locale="",
        status=QueryPlanScheduleStatus.OPEN,
    )


class QueryPlanScheduleRule(Protocol):
    """A rule a query plan schedule must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanSchedule) -> list[str]: ...


@dataclass
class QueryPlanScheduleTimezoneLengthRule:
    max_length: int

    def check(self, item: QueryPlanSchedule) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanScheduleRequiredTimezoneRule:
    message: str

    def check(self, item: QueryPlanSchedule) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanScheduleRequiredCodeRule:
    message: str

    def check(self, item: QueryPlanSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanScheduleBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: QueryPlanSchedule) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryPlanScheduleValidator:
    """Runs every rule of a query plan schedule."""

    rules: list[QueryPlanScheduleRule]

    def validate(self, item: QueryPlanSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QueryPlanSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_schedule_validator() -> QueryPlanScheduleValidator:
    return QueryPlanScheduleValidator(
        rules=[QueryPlanScheduleTimezoneLengthRule(max_length=86400), QueryPlanScheduleRequiredTimezoneRule(message="query plan schedule needs an entry"), QueryPlanScheduleRequiredCodeRule(message="query plan schedule needs this field"), QueryPlanScheduleBytesScannedRangeRule(min=120, max=120)],
    )


class QueryPlanScheduleFactor(Protocol):
    """One step of the query plan schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryPlanSchedule, value: float) -> float: ...


@dataclass
class MinimumQueryPlanScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QueryPlanSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedQueryPlanScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QueryPlanSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentQueryPlanScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryPlanSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class QueryPlanScheduleEngine:
    """Runs the query plan schedule steps in order and keeps a trace of each."""

    steps: list[QueryPlanScheduleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: QueryPlanSchedule) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[QueryPlanSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_query_plan_schedule_engine(flags: Registry) -> QueryPlanScheduleEngine:
    return QueryPlanScheduleEngine(
        steps=[MinimumQueryPlanScheduleAdjuster(minimum=24.6), FlaggedQueryPlanScheduleAdjuster(flags=flags, flag="query-plan-schedule-global", percent=3.0), PercentQueryPlanScheduleAdjuster(percent=-24.4)],
        trace=[],
        floor=4.7,
        ceiling=44104.7,
    )


@dataclass
class QueryPlanScheduleReport:
    """Totals of query plan schedules by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_query_plan_schedule_report(
    title: str,
    items: list[QueryPlanSchedule],
    clock: Clock,
) -> QueryPlanScheduleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return QueryPlanScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def query_plan_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def probe_query_plan_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("query-plan-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_query_plan_schedule_code(code: str) -> str:
    """Puts a query plan schedule code in its canonical QPS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QPS-"):
        return clean
    return f"QPS-{clean.replace(' ', '-')}"


def query_plan_schedule_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
