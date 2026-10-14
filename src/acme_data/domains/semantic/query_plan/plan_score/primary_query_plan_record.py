"""Primary query plan records: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryQueryPlanRecordStatus(StrEnum):
    """Where a primary query plan record is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PrimaryQueryPlanRecord:
    """A primary query plan record as the query plan team keeps it."""

    code: str
    name: str
    label: str
    maximum: float
    score: float
    freshness_hours: int
    status: PrimaryQueryPlanRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryQueryPlanRecordStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryQueryPlanRecordStatus) -> bool:
        match self.status:
            case PrimaryQueryPlanRecordStatus.REQUESTED:
                match next_:
                    case PrimaryQueryPlanRecordStatus.REVOKED | PrimaryQueryPlanRecordStatus.EXPIRED:
                        return True
                return False
            case PrimaryQueryPlanRecordStatus.GRANTED:
                match next_:
                    case PrimaryQueryPlanRecordStatus.REVOKED | PrimaryQueryPlanRecordStatus.EXPIRED:
                        return True
                return False
            case PrimaryQueryPlanRecordStatus.REVOKED:
                return next_ == PrimaryQueryPlanRecordStatus.EXPIRED
        return False

    def move_to(self, next_: PrimaryQueryPlanRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary query plan record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_total(self) -> float:
        return round(self.score - self.maximum, 2)

    def copy(self) -> PrimaryQueryPlanRecord:
        return PrimaryQueryPlanRecord(
            code=self.code,
            name=self.name,
            label=self.label,
            maximum=self.maximum,
            score=self.score,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_query_plan_record(code: str, name: str) -> PrimaryQueryPlanRecord:
    """Starts a primary query plan record in status requested."""
    return PrimaryQueryPlanRecord(
        code=code,
        name=name,
        label="",
        maximum=0.0,
        score=0.0,
        freshness_hours=0,
        status=PrimaryQueryPlanRecordStatus.REQUESTED,
    )


class PrimaryQueryPlanRecordRule(Protocol):
    """A rule a primary query plan record must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryQueryPlanRecord) -> list[str]: ...


@dataclass
class PrimaryQueryPlanRecordLabelLengthRule:
    max_length: int

    def check(self, item: PrimaryQueryPlanRecord) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryQueryPlanRecordAllowedLabelRule:
    allowed: list[str]

    def check(self, item: PrimaryQueryPlanRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is below minimum"]
        return []


@dataclass
class PrimaryQueryPlanRecordNameLengthRule:
    max_length: int

    def check(self, item: PrimaryQueryPlanRecord) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryQueryPlanRecordScoreRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryQueryPlanRecord) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryQueryPlanRecordRequiredNameRule:
    message: str

    def check(self, item: PrimaryQueryPlanRecord) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryQueryPlanRecordValidator:
    """Runs every rule of a primary query plan record."""

    rules: list[PrimaryQueryPlanRecordRule]

    def validate(self, item: PrimaryQueryPlanRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryQueryPlanRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryQueryPlanRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_query_plan_record_validator() -> PrimaryQueryPlanRecordValidator:
    return PrimaryQueryPlanRecordValidator(
        rules=[PrimaryQueryPlanRecordLabelLengthRule(max_length=120), PrimaryQueryPlanRecordAllowedLabelRule(allowed=["fallback"]), PrimaryQueryPlanRecordNameLengthRule(max_length=80), PrimaryQueryPlanRecordScoreRangeRule(min=6.5, max=551.9), PrimaryQueryPlanRecordRequiredNameRule(message="primary query plan record needs an entry")],
    )


class PrimaryQueryPlanRecordFactor(Protocol):
    """One step of the primary query plan record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryQueryPlanRecord, value: float) -> float: ...


@dataclass
class FlaggedPrimaryQueryPlanRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryQueryPlanRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPrimaryQueryPlanRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryQueryPlanRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NamePrimaryQueryPlanRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: PrimaryQueryPlanRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingPrimaryQueryPlanRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryQueryPlanRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryQueryPlanRecordScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: PrimaryQueryPlanRecord, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class PercentPrimaryQueryPlanRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryQueryPlanRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryQueryPlanRecordEngine:
    """Runs the primary query plan record steps in order and keeps a trace of each."""

    steps: list[PrimaryQueryPlanRecordFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PrimaryQueryPlanRecord) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryQueryPlanRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_primary_query_plan_record_engine(flags: Registry) -> PrimaryQueryPlanRecordEngine:
    return PrimaryQueryPlanRecordEngine(
        steps=[FlaggedPrimaryQueryPlanRecordAdjuster(flags=flags, flag="primary-query-plan-record-regional", percent=-4.8), MinimumPrimaryQueryPlanRecordAdjuster(minimum=47.7), NamePrimaryQueryPlanRecordAdjuster(factors={"central": 0.73, "east": 1.25}), RoundingPrimaryQueryPlanRecordAdjuster(step=0.1), PrimaryQueryPlanRecordScoreOffsetAdjuster(weight=1.89), PercentPrimaryQueryPlanRecordAdjuster(percent=9.2)],
        trace=[],
        floor=0.8,
        ceiling=78736.7,
    )


@dataclass
class PrimaryQueryPlanRecordReport:
    """Totals of primary query plan records by name."""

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


def build_primary_query_plan_record_report(
    title: str,
    items: list[PrimaryQueryPlanRecord],
    clock: Clock,
) -> PrimaryQueryPlanRecordReport:
    groups: dict[str, list[PrimaryQueryPlanRecord]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryQueryPlanRecord] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return PrimaryQueryPlanRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_query_plan_record_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def primary_query_plan_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.49
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_primary_query_plan_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-query-plan-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_primary_query_plan_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
