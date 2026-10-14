"""Rollback cycles: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollbackCycleStatus(StrEnum):
    """Where a rollback cycle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollbackCycle:
    """The record of a rollback cycle and its current status."""

    code: str
    name: str
    source: str
    capacity: int
    timezone: str
    score: float
    segment: str
    contact_email: str
    status: RollbackCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackCycleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollbackCycleStatus) -> bool:
        match self.status:
            case RollbackCycleStatus.PROPOSED:
                match next_:
                    case RollbackCycleStatus.REJECTED | RollbackCycleStatus.WITHDRAWN:
                        return True
                return False
            case RollbackCycleStatus.APPROVED:
                return next_ == RollbackCycleStatus.WITHDRAWN
            case RollbackCycleStatus.REJECTED:
                match next_:
                    case RollbackCycleStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RollbackCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_exposure(self) -> float:
        return round(self.score + float(self.capacity), 2)

    def copy(self) -> RollbackCycle:
        return RollbackCycle(
            code=self.code,
            name=self.name,
            source=self.source,
            capacity=self.capacity,
            timezone=self.timezone,
            score=self.score,
            segment=self.segment,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_rollback_cycle(code: str, name: str) -> RollbackCycle:
    """Starts a rollback cycle in status proposed."""
    return RollbackCycle(
        code=code,
        name=name,
        source="",
        capacity=0,
        timezone="",
        score=0.0,
        segment="",
        contact_email="",
        status=RollbackCycleStatus.PROPOSED,
    )


class RollbackCycleRule(Protocol):
    """A rule a rollback cycle must pass. Check returns its problems, or none."""

    def check(self, item: RollbackCycle) -> list[str]: ...


@dataclass
class RollbackCycleRequiredTimezoneRule:
    message: str

    def check(self, item: RollbackCycle) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackCycleAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: RollbackCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is blocked"]
        return []


@dataclass
class RollbackCycleCapacityRangeRule:
    min: int
    max: int

    def check(self, item: RollbackCycle) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollbackCycleRequiredSourceRule:
    message: str

    def check(self, item: RollbackCycle) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackCycleCodePrefixRule:
    prefix: str

    def check(self, item: RollbackCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollbackCycleScoreRangeRule:
    min: float
    max: float

    def check(self, item: RollbackCycle) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class RollbackCycleValidator:
    """Runs every rule of a rollback cycle."""

    rules: list[RollbackCycleRule]

    def validate(self, item: RollbackCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollbackCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollbackCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rollback_cycle_validator() -> RollbackCycleValidator:
    return RollbackCycleValidator(
        rules=[RollbackCycleRequiredTimezoneRule(message="rollback cycle needs a value"), RollbackCycleAllowedTimezoneRule(allowed=["lenient", "weighted", "primary"]), RollbackCycleCapacityRangeRule(min=255, max=255), RollbackCycleRequiredSourceRule(message="rollback cycle needs a value"), RollbackCycleCodePrefixRule(prefix="ACM"), RollbackCycleScoreRangeRule(min=2.6, max=974.0)],
    )


@dataclass
class RollbackCycleView:
    """How screens and exports show a rollback cycle."""

    code: str
    name: str
    source: str
    capacity: str
    timezone: str
    score_text: str
    segment_text: str
    contact_email: str
    status_label: str


def to_rollback_cycle_view(item: RollbackCycle) -> RollbackCycleView:
    return RollbackCycleView(
        code=item.code,
        name=truncate(item.name, 80),
        source=item.source,
        capacity=str(item.capacity),
        timezone=item.timezone,
        score_text=format(item.score, ".2f"),
        segment_text=truncate(item.segment, 120),
        contact_email=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_rollback_cycle_views(items: list[RollbackCycle]) -> list[RollbackCycleView]:
    views: list[RollbackCycleView] = []
    for item in items:
        views.append(to_rollback_cycle_view(item))
    return views


def sum_rollback_cycle_view(view: RollbackCycleView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_score = float(view.score_text)
    return float(parsed_capacity) + parsed_score


@dataclass
class RollbackCycleReport:
    """Totals of rollback cycles by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_rollback_cycle_report(title: str, items: list[RollbackCycle], clock: Clock) -> RollbackCycleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return RollbackCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rollback_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 2673.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 2673.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_rollback_cycle_code(code: str) -> str:
    """Puts a rollback cycle code in its canonical RC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RC-"):
        return clean
    return f"RC-{clean.replace(' ', '-')}"


def probe_rollback_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rollback-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
