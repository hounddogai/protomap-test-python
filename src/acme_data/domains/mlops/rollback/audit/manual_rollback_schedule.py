"""Manual rollback schedules: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualRollbackScheduleStatus(StrEnum):
    """Where a manual rollback schedule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualRollbackSchedule:
    """The record of a manual rollback schedule and its current status."""

    code: str
    label: str
    bytes_scanned: int
    feature_name: str
    category: str
    status: ManualRollbackScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualRollbackScheduleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualRollbackScheduleStatus) -> bool:
        match self.status:
            case ManualRollbackScheduleStatus.PROPOSED:
                match next_:
                    case ManualRollbackScheduleStatus.APPROVED | ManualRollbackScheduleStatus.REJECTED:
                        return True
                return False
            case ManualRollbackScheduleStatus.APPROVED:
                return next_ == ManualRollbackScheduleStatus.REJECTED or next_ == ManualRollbackScheduleStatus.WITHDRAWN
            case ManualRollbackScheduleStatus.REJECTED:
                return next_ == ManualRollbackScheduleStatus.WITHDRAWN
        return False

    def move_to(self, next_: ManualRollbackScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual rollback schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return float(self.bytes_scanned)

    def copy(self) -> ManualRollbackSchedule:
        return ManualRollbackSchedule(
            code=self.code,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            feature_name=self.feature_name,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_manual_rollback_schedule(code: str, label: str) -> ManualRollbackSchedule:
    """Starts a manual rollback schedule in status proposed."""
    return ManualRollbackSchedule(
        code=code,
        label=label,
        bytes_scanned=0,
        feature_name="",
        category="",
        status=ManualRollbackScheduleStatus.PROPOSED,
    )


class ManualRollbackScheduleRule(Protocol):
    """A rule a manual rollback schedule must pass. Check returns its problems, or none."""

    def check(self, item: ManualRollbackSchedule) -> list[str]: ...


@dataclass
class ManualRollbackScheduleRequiredCategoryRule:
    message: str

    def check(self, item: ManualRollbackSchedule) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualRollbackScheduleAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ManualRollbackSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is unknown"]
        return []


@dataclass
class ManualRollbackScheduleRequiredCodeRule:
    message: str

    def check(self, item: ManualRollbackSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualRollbackScheduleRequiredFeatureNameRule:
    message: str

    def check(self, item: ManualRollbackSchedule) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualRollbackScheduleLabelLengthRule:
    max_length: int

    def check(self, item: ManualRollbackSchedule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualRollbackScheduleValidator:
    """Runs every rule of a manual rollback schedule."""

    rules: list[ManualRollbackScheduleRule]

    def validate(self, item: ManualRollbackSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualRollbackSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualRollbackSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_rollback_schedule_validator() -> ManualRollbackScheduleValidator:
    return ManualRollbackScheduleValidator(
        rules=[ManualRollbackScheduleRequiredCategoryRule(message="manual rollback schedule needs a value"), ManualRollbackScheduleAllowedLabelRule(allowed=["lenient"]), ManualRollbackScheduleRequiredCodeRule(message="manual rollback schedule needs this field"), ManualRollbackScheduleRequiredFeatureNameRule(message="manual rollback schedule needs an entry"), ManualRollbackScheduleLabelLengthRule(max_length=32)],
    )


class ManualRollbackScheduleStep(Protocol):
    """One step of the manual rollback schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualRollbackSchedule, value: float) -> float: ...


@dataclass
class ManualRollbackScheduleBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: ManualRollbackSchedule, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class TieredManualRollbackScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualRollbackSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedManualRollbackScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualRollbackSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentManualRollbackScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualRollbackSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualRollbackScheduleEngine:
    """Runs the manual rollback schedule steps in order and keeps a trace of each."""

    steps: list[ManualRollbackScheduleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualRollbackSchedule) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualRollbackSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_rollback_schedule_engine(flags: Registry) -> ManualRollbackScheduleEngine:
    return ManualRollbackScheduleEngine(
        steps=[ManualRollbackScheduleBytesScannedOffsetAdjuster(weight=0.38), TieredManualRollbackScheduleAdjuster(bounds=[1912.0, 8375.0, 8586.0], rates=[0.94, 0.83, 0.85]), FlaggedManualRollbackScheduleAdjuster(flags=flags, flag="manual-rollback-schedule-scheduled", percent=6.8), PercentManualRollbackScheduleAdjuster(percent=-10.8)],
        trace=[],
        floor=4.3,
        ceiling=56410.3,
    )


@dataclass
class ManualRollbackScheduleReport:
    """Totals of manual rollback schedules by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_manual_rollback_schedule_report(
    title: str,
    items: list[ManualRollbackSchedule],
    clock: Clock,
) -> ManualRollbackScheduleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ManualRollbackScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def manual_rollback_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.04
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_manual_rollback_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_rollback_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 60676.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 60676.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_manual_rollback_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-rollback-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
