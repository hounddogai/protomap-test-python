"""Global retention cycles: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalRetentionCycleStatus(StrEnum):
    """Where a global retention cycle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GlobalRetentionCycle:
    """The record of a global retention cycle and its current status."""

    code: str
    name: str
    locale: str
    window_days: int
    floor_value: float
    status: GlobalRetentionCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalRetentionCycleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalRetentionCycleStatus) -> bool:
        match self.status:
            case GlobalRetentionCycleStatus.CREATED:
                return next_ == GlobalRetentionCycleStatus.PUBLISHED or next_ == GlobalRetentionCycleStatus.RETIRED
            case GlobalRetentionCycleStatus.VALIDATED:
                return next_ == GlobalRetentionCycleStatus.PUBLISHED or next_ == GlobalRetentionCycleStatus.RETIRED
            case GlobalRetentionCycleStatus.PUBLISHED:
                return next_ == GlobalRetentionCycleStatus.RETIRED
        return False

    def move_to(self, next_: GlobalRetentionCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global retention cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'global retention cycle'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.window_days) * self.floor_value, 2)

    def copy(self) -> GlobalRetentionCycle:
        return GlobalRetentionCycle(
            code=self.code,
            name=self.name,
            locale=self.locale,
            window_days=self.window_days,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_global_retention_cycle(code: str, name: str) -> GlobalRetentionCycle:
    """Starts a global retention cycle in status created."""
    return GlobalRetentionCycle(
        code=code,
        name=name,
        locale="",
        window_days=0,
        floor_value=0.0,
        status=GlobalRetentionCycleStatus.CREATED,
    )


class GlobalRetentionCycleRule(Protocol):
    """A rule a global retention cycle must pass. Check returns its problems, or none."""

    def check(self, item: GlobalRetentionCycle) -> list[str]: ...


@dataclass
class GlobalRetentionCycleRequiredLocaleRule:
    message: str

    def check(self, item: GlobalRetentionCycle) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalRetentionCycleLocaleLengthRule:
    max_length: int

    def check(self, item: GlobalRetentionCycle) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalRetentionCycleCodePrefixRule:
    prefix: str

    def check(self, item: GlobalRetentionCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalRetentionCycleValidator:
    """Runs every rule of a global retention cycle."""

    rules: list[GlobalRetentionCycleRule]

    def validate(self, item: GlobalRetentionCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalRetentionCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalRetentionCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_retention_cycle_validator() -> GlobalRetentionCycleValidator:
    return GlobalRetentionCycleValidator(
        rules=[GlobalRetentionCycleRequiredLocaleRule(message="global retention cycle needs this field"), GlobalRetentionCycleLocaleLengthRule(max_length=3600), GlobalRetentionCycleCodePrefixRule(prefix="OPS")],
    )


class GlobalRetentionCycleAdjuster(Protocol):
    """One step of the global retention cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalRetentionCycle, value: float) -> float: ...


@dataclass
class CapGlobalRetentionCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalRetentionCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedGlobalRetentionCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalRetentionCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumGlobalRetentionCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalRetentionCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlobalRetentionCycleWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: GlobalRetentionCycle, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class TieredGlobalRetentionCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalRetentionCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlobalRetentionCycleEngine:
    """Runs the global retention cycle steps in order and keeps a trace of each."""

    steps: list[GlobalRetentionCycleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalRetentionCycle) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalRetentionCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_retention_cycle_engine(flags: Registry) -> GlobalRetentionCycleEngine:
    return GlobalRetentionCycleEngine(
        steps=[CapGlobalRetentionCycleAdjuster(cap=19662.0), FlaggedGlobalRetentionCycleAdjuster(flags=flags, flag="global-retention-cycle-global", percent=1.2), MinimumGlobalRetentionCycleAdjuster(minimum=6.7), GlobalRetentionCycleWindowDaysOffsetAdjuster(weight=0.89), TieredGlobalRetentionCycleAdjuster(bounds=[1875.0, 6306.0, 7142.0, 7788.0], rates=[1.01, 1.16, 1.18, 0.89])],
        trace=[],
        floor=2.0,
        ceiling=28491.5,
    )


@dataclass
class GlobalRetentionCycleReport:
    """Totals of global retention cycles by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_global_retention_cycle_report(
    title: str,
    items: list[GlobalRetentionCycle],
    clock: Clock,
) -> GlobalRetentionCycleReport:
    groups: dict[str, list[GlobalRetentionCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalRetentionCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return GlobalRetentionCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_global_retention_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-retention-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def global_retention_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.25
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_global_retention_cycle_code(code: str) -> str:
    """Puts a global retention cycle code in its canonical GRC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GRC-"):
        return clean
    return f"GRC-{clean.replace(' ', '-')}"
