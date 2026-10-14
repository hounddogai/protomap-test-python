"""Rollback baselines: the record, its validation rules, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.targets.training_run_mapping import (
    TrainingRunMapping,
    training_run_mapping_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollbackBaselineStatus(StrEnum):
    """Where a rollback baseline is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RollbackBaseline:
    """A rollback baseline as the rollback team keeps it."""

    code: str
    name: str
    notes: str
    summary: str
    ratio: float
    amount: float
    channel: str
    timezone: str
    accuracy: float
    status: RollbackBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackBaselineStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RollbackBaselineStatus) -> bool:
        match self.status:
            case RollbackBaselineStatus.OPEN:
                return next_ == RollbackBaselineStatus.REOPENED
            case RollbackBaselineStatus.IN_REVIEW:
                match next_:
                    case RollbackBaselineStatus.RESOLVED:
                        return True
                return False
            case RollbackBaselineStatus.RESOLVED:
                return next_ == RollbackBaselineStatus.REOPENED
            case RollbackBaselineStatus.REOPENED:
                return next_ == RollbackBaselineStatus.ARCHIVED
        return False

    def move_to(self, next_: RollbackBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_value(self) -> float:
        return round(self.ratio * self.accuracy, 2)

    def copy(self) -> RollbackBaseline:
        return RollbackBaseline(
            code=self.code,
            name=self.name,
            notes=self.notes,
            summary=self.summary,
            ratio=self.ratio,
            amount=self.amount,
            channel=self.channel,
            timezone=self.timezone,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_rollback_baseline(code: str, name: str) -> RollbackBaseline:
    """Starts a rollback baseline in status open."""
    return RollbackBaseline(
        code=code,
        name=name,
        notes="",
        summary="",
        ratio=0.0,
        amount=0.0,
        channel="",
        timezone="",
        accuracy=0.0,
        status=RollbackBaselineStatus.OPEN,
    )


class RollbackBaselineRule(Protocol):
    """A rule a rollback baseline must pass. Check returns its problems, or none."""

    def check(self, item: RollbackBaseline) -> list[str]: ...


@dataclass
class RollbackBaselineNameLengthRule:
    max_length: int

    def check(self, item: RollbackBaseline) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackBaselineSummaryLengthRule:
    max_length: int

    def check(self, item: RollbackBaseline) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackBaselineRatioRangeRule:
    min: float
    max: float

    def check(self, item: RollbackBaseline) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class RollbackBaselineRequiredNameRule:
    message: str

    def check(self, item: RollbackBaseline) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackBaselineRequiredCodeRule:
    message: str

    def check(self, item: RollbackBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackBaselineRequiredNotesRule:
    message: str

    def check(self, item: RollbackBaseline) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackBaselineValidator:
    """Runs every rule of a rollback baseline."""

    rules: list[RollbackBaselineRule]

    def validate(self, item: RollbackBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollbackBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollbackBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rollback_baseline_validator() -> RollbackBaselineValidator:
    return RollbackBaselineValidator(
        rules=[RollbackBaselineNameLengthRule(max_length=120), RollbackBaselineSummaryLengthRule(max_length=1000), RollbackBaselineRatioRangeRule(min=1.0, max=2008.8), RollbackBaselineRequiredNameRule(message="rollback baseline needs this field"), RollbackBaselineRequiredCodeRule(message="rollback baseline needs a value"), RollbackBaselineRequiredNotesRule(message="rollback baseline needs an entry")],
    )


class RollbackBaselineAdjuster(Protocol):
    """One step of the rollback baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollbackBaseline, value: float) -> float: ...


@dataclass
class TieredRollbackBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollbackBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapRollbackBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollbackBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RollbackBaselineAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: RollbackBaseline, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class ChannelRollbackBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: RollbackBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedRollbackBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollbackBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollbackBaselineEngine:
    """Runs the rollback baseline steps in order and keeps a trace of each."""

    steps: list[RollbackBaselineAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollbackBaseline) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollbackBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rollback_baseline_engine(flags: Registry) -> RollbackBaselineEngine:
    return RollbackBaselineEngine(
        steps=[TieredRollbackBaselineAdjuster(bounds=[4071.0, 4868.0, 5611.0], rates=[1.17, 0.96, 1.15]), CapRollbackBaselineAdjuster(cap=47505.0), RollbackBaselineAmountOffsetAdjuster(weight=1.0), ChannelRollbackBaselineAdjuster(factors={"north": 0.96, "central": 1.2, "south": 1.07}), FlaggedRollbackBaselineAdjuster(flags=flags, flag="rollback-baseline-fallback", percent=-7.0)],
        trace=[],
        floor=3.4,
        ceiling=12592.3,
    )


@dataclass
class RollbackBaselineReport:
    """Totals of rollback baselines by channel."""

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


def build_rollback_baseline_report(
    title: str,
    items: list[RollbackBaseline],
    clock: Clock,
) -> RollbackBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return RollbackBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_rollback_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rollback-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def rollback_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def rollback_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.87
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_rollback_baseline_code(code: str) -> str:
    """Puts a rollback baseline code in its canonical RB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RB-"):
        return clean
    return f"RB-{clean.replace(' ', '-')}"


def summarize_training_run_mappings_for_baseline(items: list[TrainingRunMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_rollback_baselines_from_mapping(items: list[TrainingRunMapping]) -> list[RollbackBaseline]:
    out: list[RollbackBaseline] = []
    for item in items:
        derived = new_rollback_baseline(item.code + "-plan", item.label())
        out.append(derived)
    return out


def project_rollback_baseline(item: RollbackBaseline) -> float:
    return training_run_mapping_weight(8, True)
