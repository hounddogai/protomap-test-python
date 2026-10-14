"""Query plan cycles: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class QueryPlanCycleStatus(StrEnum):
    """Where a query plan cycle is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class QueryPlanCycle:
    """A query plan cycle as the query plan team keeps it."""

    code: str
    name: str
    freshness_hours: int
    priority: int
    null_ratio: float
    duration_minutes: int
    limit: int
    owner_id: str
    owner_team: str
    weight: float
    status: QueryPlanCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanCycleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanCycleStatus) -> bool:
        match self.status:
            case QueryPlanCycleStatus.DRAFT:
                return next_ == QueryPlanCycleStatus.PENDING or next_ == QueryPlanCycleStatus.CLOSED
            case QueryPlanCycleStatus.PENDING:
                return next_ == QueryPlanCycleStatus.ACTIVE
            case QueryPlanCycleStatus.ACTIVE:
                match next_:
                    case QueryPlanCycleStatus.SUSPENDED:
                        return True
                return False
            case QueryPlanCycleStatus.SUSPENDED:
                return next_ == QueryPlanCycleStatus.CLOSED
        return False

    def move_to(self, next_: QueryPlanCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_total(self) -> float:
        return round(self.null_ratio - self.weight, 2)

    def copy(self) -> QueryPlanCycle:
        return QueryPlanCycle(
            code=self.code,
            name=self.name,
            freshness_hours=self.freshness_hours,
            priority=self.priority,
            null_ratio=self.null_ratio,
            duration_minutes=self.duration_minutes,
            limit=self.limit,
            owner_id=self.owner_id,
            owner_team=self.owner_team,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_query_plan_cycle(code: str, name: str) -> QueryPlanCycle:
    """Starts a query plan cycle in status draft."""
    return QueryPlanCycle(
        code=code,
        name=name,
        freshness_hours=0,
        priority=0,
        null_ratio=0.0,
        duration_minutes=0,
        limit=0,
        owner_id="",
        owner_team="",
        weight=0.0,
        status=QueryPlanCycleStatus.DRAFT,
    )


class QueryPlanCycleRule(Protocol):
    """A rule a query plan cycle must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanCycle) -> list[str]: ...


@dataclass
class QueryPlanCycleFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: QueryPlanCycle) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryPlanCycleRequiredNameRule:
    message: str

    def check(self, item: QueryPlanCycle) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanCycleCodeLengthRule:
    max_length: int

    def check(self, item: QueryPlanCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanCycleDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: QueryPlanCycle) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryPlanCyclePriorityRangeRule:
    min: int
    max: int

    def check(self, item: QueryPlanCycle) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryPlanCycleValidator:
    """Runs every rule of a query plan cycle."""

    rules: list[QueryPlanCycleRule]

    def validate(self, item: QueryPlanCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QueryPlanCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_cycle_validator() -> QueryPlanCycleValidator:
    return QueryPlanCycleValidator(
        rules=[QueryPlanCycleFreshnessHoursRangeRule(min=16, max=80), QueryPlanCycleRequiredNameRule(message="query plan cycle needs a value"), QueryPlanCycleCodeLengthRule(max_length=32), QueryPlanCycleDurationMinutesRangeRule(min=64, max=86400), QueryPlanCyclePriorityRangeRule(min=16, max=64)],
    )


@dataclass
class QueryPlanCycleReport:
    """Totals of query plan cycles by owner team."""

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


def build_query_plan_cycle_report(title: str, items: list[QueryPlanCycle], clock: Clock) -> QueryPlanCycleReport:
    groups: dict[str, list[QueryPlanCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[QueryPlanCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return QueryPlanCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_query_plan_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("query-plan-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_query_plan_cycle(score: float) -> str:
    """Names the band a query plan cycle score falls in."""
    if score < 35.6:
        return "low"
    if score < 45.3:
        return "elevated"
    if score < 74.8:
        return "minimal"
    return "medium"


def query_plan_cycle_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
