"""Lenient cache entry assignments: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientCacheEntryAssignmentStatus(StrEnum):
    """Where a lenient cache entry assignment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LenientCacheEntryAssignment:
    """A lenient cache entry assignment. Its code is unique within a tenant."""

    code: str
    name: str
    limit: int
    column: str
    dataset_id: str
    checksum: str
    status: LenientCacheEntryAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientCacheEntryAssignmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LenientCacheEntryAssignmentStatus) -> bool:
        match self.status:
            case LenientCacheEntryAssignmentStatus.IDLE:
                match next_:
                    case LenientCacheEntryAssignmentStatus.WARMING:
                        return True
                return False
            case LenientCacheEntryAssignmentStatus.WARMING:
                match next_:
                    case LenientCacheEntryAssignmentStatus.READY:
                        return True
                return False
            case LenientCacheEntryAssignmentStatus.READY:
                match next_:
                    case LenientCacheEntryAssignmentStatus.STOPPED:
                        return True
                return False
            case LenientCacheEntryAssignmentStatus.DRAINING:
                return next_ == LenientCacheEntryAssignmentStatus.STOPPED
        return False

    def move_to(self, next_: LenientCacheEntryAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient cache entry assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return float(self.limit)

    def copy(self) -> LenientCacheEntryAssignment:
        return LenientCacheEntryAssignment(
            code=self.code,
            name=self.name,
            limit=self.limit,
            column=self.column,
            dataset_id=self.dataset_id,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_lenient_cache_entry_assignment(code: str, name: str) -> LenientCacheEntryAssignment:
    """Starts a lenient cache entry assignment in status idle."""
    return LenientCacheEntryAssignment(
        code=code,
        name=name,
        limit=0,
        column="",
        dataset_id="",
        checksum="",
        status=LenientCacheEntryAssignmentStatus.IDLE,
    )


class LenientCacheEntryAssignmentRule(Protocol):
    """A rule a lenient cache entry assignment must pass. Check returns its problems, or none."""

    def check(self, item: LenientCacheEntryAssignment) -> list[str]: ...


@dataclass
class LenientCacheEntryAssignmentLimitRangeRule:
    min: int
    max: int

    def check(self, item: LenientCacheEntryAssignment) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientCacheEntryAssignmentNameLengthRule:
    max_length: int

    def check(self, item: LenientCacheEntryAssignment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientCacheEntryAssignmentRequiredColumnRule:
    message: str

    def check(self, item: LenientCacheEntryAssignment) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientCacheEntryAssignmentAllowedNameRule:
    allowed: list[str]

    def check(self, item: LenientCacheEntryAssignment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is out of range"]
        return []


@dataclass
class LenientCacheEntryAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: LenientCacheEntryAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientCacheEntryAssignmentValidator:
    """Runs every rule of a lenient cache entry assignment."""

    rules: list[LenientCacheEntryAssignmentRule]

    def validate(self, item: LenientCacheEntryAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientCacheEntryAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientCacheEntryAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_cache_entry_assignment_validator() -> LenientCacheEntryAssignmentValidator:
    return LenientCacheEntryAssignmentValidator(
        rules=[LenientCacheEntryAssignmentLimitRangeRule(min=64, max=1000), LenientCacheEntryAssignmentNameLengthRule(max_length=86400), LenientCacheEntryAssignmentRequiredColumnRule(message="lenient cache entry assignment needs a value"), LenientCacheEntryAssignmentAllowedNameRule(allowed=["legacy", "tiered"]), LenientCacheEntryAssignmentCodeLengthRule(max_length=3600)],
    )


class LenientCacheEntryAssignmentAdjuster(Protocol):
    """One step of the lenient cache entry assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientCacheEntryAssignment, value: float) -> float: ...


@dataclass
class TieredLenientCacheEntryAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientCacheEntryAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameLenientCacheEntryAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: LenientCacheEntryAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedLenientCacheEntryAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientCacheEntryAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientCacheEntryAssignmentEngine:
    """Runs the lenient cache entry assignment steps in order and keeps a trace of each."""

    steps: list[LenientCacheEntryAssignmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientCacheEntryAssignment) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[LenientCacheEntryAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_cache_entry_assignment_engine(flags: Registry) -> LenientCacheEntryAssignmentEngine:
    return LenientCacheEntryAssignmentEngine(
        steps=[TieredLenientCacheEntryAssignmentAdjuster(bounds=[3409.0, 6717.0, 7544.0, 9086.0], rates=[1.11, 1.15, 1.13, 1.14]), NameLenientCacheEntryAssignmentAdjuster(factors={"north": 1.3}), FlaggedLenientCacheEntryAssignmentAdjuster(flags=flags, flag="lenient-cache-entry-assignment-lenient", percent=5.4)],
        trace=[],
        floor=0.7,
        ceiling=76727.0,
    )


@dataclass
class LenientCacheEntryAssignmentReport:
    """Totals of lenient cache entry assignments by name."""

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


def build_lenient_cache_entry_assignment_report(
    title: str,
    items: list[LenientCacheEntryAssignment],
    clock: Clock,
) -> LenientCacheEntryAssignmentReport:
    groups: dict[str, list[LenientCacheEntryAssignment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientCacheEntryAssignment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return LenientCacheEntryAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_cache_entry_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def probe_lenient_cache_entry_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-cache-entry-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
