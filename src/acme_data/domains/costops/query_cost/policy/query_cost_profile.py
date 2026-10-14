"""Query cost profiles: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class QueryCostProfileStatus(StrEnum):
    """Where a query cost profile is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class QueryCostProfile:
    """One query cost profile, with what the planners need to act on it."""

    code: str
    label: str
    description: str
    watermark: int
    row_count: int
    visible: bool
    source: str
    batch_size: int
    updated_at: int
    ends_at: int
    sequence: int
    status: QueryCostProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostProfileStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: QueryCostProfileStatus) -> bool:
        match self.status:
            case QueryCostProfileStatus.PLANNED:
                match next_:
                    case QueryCostProfileStatus.IN_PROGRESS | QueryCostProfileStatus.COMPLETED:
                        return True
                return False
            case QueryCostProfileStatus.SCHEDULED:
                match next_:
                    case QueryCostProfileStatus.IN_PROGRESS | QueryCostProfileStatus.COMPLETED:
                        return True
                return False
            case QueryCostProfileStatus.IN_PROGRESS:
                match next_:
                    case QueryCostProfileStatus.COMPLETED | QueryCostProfileStatus.CANCELLED:
                        return True
                return False
            case QueryCostProfileStatus.COMPLETED:
                return next_ == QueryCostProfileStatus.CANCELLED
        return False

    def move_to(self, next_: QueryCostProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_total(self) -> float:
        return round(float(self.row_count) - float(self.sequence), 2)

    def copy(self) -> QueryCostProfile:
        return QueryCostProfile(
            code=self.code,
            label=self.label,
            description=self.description,
            watermark=self.watermark,
            row_count=self.row_count,
            visible=self.visible,
            source=self.source,
            batch_size=self.batch_size,
            updated_at=self.updated_at,
            ends_at=self.ends_at,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_query_cost_profile(code: str, label: str) -> QueryCostProfile:
    """Starts a query cost profile in status planned."""
    return QueryCostProfile(
        code=code,
        label=label,
        description="",
        watermark=0,
        row_count=0,
        visible=False,
        source="",
        batch_size=0,
        updated_at=0,
        ends_at=0,
        sequence=0,
        status=QueryCostProfileStatus.PLANNED,
    )


class QueryCostProfileRule(Protocol):
    """A rule a query cost profile must pass. Check returns its problems, or none."""

    def check(self, item: QueryCostProfile) -> list[str]: ...


@dataclass
class QueryCostProfileVisibleGuardRule:
    limit: int

    def check(self, item: QueryCostProfile) -> list[str]:
        if item.visible and item.watermark > self.limit:
            return [f"watermark {item.watermark} exceeds {self.limit} while visible"]
        return []


@dataclass
class QueryCostProfileLabelLengthRule:
    max_length: int

    def check(self, item: QueryCostProfile) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostProfileDescriptionLengthRule:
    max_length: int

    def check(self, item: QueryCostProfile) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostProfileWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: QueryCostProfile) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class QueryCostProfileCodePrefixRule:
    prefix: str

    def check(self, item: QueryCostProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QueryCostProfileBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: QueryCostProfile) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class QueryCostProfileValidator:
    """Runs every rule of a query cost profile."""

    rules: list[QueryCostProfileRule]

    def validate(self, item: QueryCostProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QueryCostProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryCostProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_cost_profile_validator() -> QueryCostProfileValidator:
    return QueryCostProfileValidator(
        rules=[QueryCostProfileVisibleGuardRule(limit=3600), QueryCostProfileLabelLengthRule(max_length=1000), QueryCostProfileDescriptionLengthRule(max_length=32), QueryCostProfileWatermarkRangeRule(min=16, max=32), QueryCostProfileCodePrefixRule(prefix="REF"), QueryCostProfileBatchSizeRangeRule(min=64, max=3600)],
    )


class QueryCostProfileModifier(Protocol):
    """One step of the query cost profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryCostProfile, value: float) -> float: ...


@dataclass
class TieredQueryCostProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QueryCostProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedQueryCostProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QueryCostProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourceQueryCostProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: QueryCostProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingQueryCostProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QueryCostProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class QueryCostProfileEngine:
    """Runs the query cost profile steps in order and keeps a trace of each."""

    steps: list[QueryCostProfileModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: QueryCostProfile) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QueryCostProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_query_cost_profile_engine(flags: Registry) -> QueryCostProfileEngine:
    return QueryCostProfileEngine(
        steps=[TieredQueryCostProfileAdjuster(bounds=[2369.0, 8376.0, 9170.0], rates=[1.12, 0.96, 0.92]), FlaggedQueryCostProfileAdjuster(flags=flags, flag="query-cost-profile-scheduled", percent=-7.4), SourceQueryCostProfileAdjuster(factors={"online": 1.17, "retail": 1.21}), RoundingQueryCostProfileAdjuster(step=0.05)],
        trace=[],
        floor=3.1,
        ceiling=2834.9,
    )


@dataclass
class QueryCostProfileReport:
    """Totals of query cost profiles by source."""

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


def build_query_cost_profile_report(
    title: str,
    items: list[QueryCostProfile],
    clock: Clock,
) -> QueryCostProfileReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return QueryCostProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_query_cost_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("query-cost-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def query_cost_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 5834.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 5834.0:
            break
        spent += amount
        accepted += 1
    return accepted
