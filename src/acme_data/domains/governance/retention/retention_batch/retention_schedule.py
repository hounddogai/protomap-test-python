"""Retention schedules: the record, its validation rules, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.rule_threshold.masking_rule_profile import MaskingRuleProfile
from acme_data.domains.governance.masking_rule.rule_threshold.weighted_masking_rule_threshold import (
    weighted_masking_rule_threshold_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RetentionScheduleStatus(StrEnum):
    """Where a retention schedule is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RetentionSchedule:
    """One retention schedule, with what the planners need to act on it."""

    code: str
    title: str
    external_ref: str
    ceiling: float
    rate: float
    status: RetentionScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionScheduleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RetentionScheduleStatus) -> bool:
        match self.status:
            case RetentionScheduleStatus.CREATED:
                return next_ == RetentionScheduleStatus.RETIRED
            case RetentionScheduleStatus.VALIDATED:
                return next_ == RetentionScheduleStatus.PUBLISHED
            case RetentionScheduleStatus.PUBLISHED:
                return next_ == RetentionScheduleStatus.RETIRED
        return False

    def move_to(self, next_: RetentionScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_load(self) -> float:
        return round(self.rate + self.ceiling, 2)

    def copy(self) -> RetentionSchedule:
        return RetentionSchedule(
            code=self.code,
            title=self.title,
            external_ref=self.external_ref,
            ceiling=self.ceiling,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_retention_schedule(code: str, title: str) -> RetentionSchedule:
    """Starts a retention schedule in status created."""
    return RetentionSchedule(
        code=code,
        title=title,
        external_ref="",
        ceiling=0.0,
        rate=0.0,
        status=RetentionScheduleStatus.CREATED,
    )


class RetentionScheduleRule(Protocol):
    """A rule a retention schedule must pass. Check returns its problems, or none."""

    def check(self, item: RetentionSchedule) -> list[str]: ...


@dataclass
class RetentionScheduleRateRangeRule:
    min: float
    max: float

    def check(self, item: RetentionSchedule) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RetentionScheduleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RetentionSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class RetentionScheduleCodeLengthRule:
    max_length: int

    def check(self, item: RetentionSchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionScheduleRequiredTitleRule:
    message: str

    def check(self, item: RetentionSchedule) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionScheduleValidator:
    """Runs every rule of a retention schedule."""

    rules: list[RetentionScheduleRule]

    def validate(self, item: RetentionSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RetentionSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RetentionSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_retention_schedule_validator() -> RetentionScheduleValidator:
    return RetentionScheduleValidator(
        rules=[RetentionScheduleRateRangeRule(min=6.6, max=1965.7), RetentionScheduleAllowedCodeRule(allowed=["rolling", "tiered", "legacy"]), RetentionScheduleCodeLengthRule(max_length=80), RetentionScheduleRequiredTitleRule(message="retention schedule needs an entry")],
    )


class RetentionScheduleFactor(Protocol):
    """One step of the retention schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RetentionSchedule, value: float) -> float: ...


@dataclass
class MinimumRetentionScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RetentionSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredRetentionScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RetentionSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapRetentionScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RetentionSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingRetentionScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RetentionSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RetentionScheduleEngine:
    """Runs the retention schedule steps in order and keeps a trace of each."""

    steps: list[RetentionScheduleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RetentionSchedule) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[RetentionSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_retention_schedule_engine() -> RetentionScheduleEngine:
    return RetentionScheduleEngine(
        steps=[MinimumRetentionScheduleAdjuster(minimum=32.6), TieredRetentionScheduleAdjuster(bounds=[1753.0, 2780.0], rates=[0.83, 1.07]), CapRetentionScheduleAdjuster(cap=35184.0), RoundingRetentionScheduleAdjuster(step=5.0)],
        trace=[],
        floor=3.1,
        ceiling=67729.4,
    )


@dataclass
class RetentionScheduleReport:
    """Totals of retention schedules by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_retention_schedule_report(
    title: str,
    items: list[RetentionSchedule],
    clock: Clock,
) -> RetentionScheduleReport:
    groups: dict[str, list[RetentionSchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RetentionSchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return RetentionScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def retention_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.89
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_retention_schedule(score: float) -> str:
    """Names the band a retention schedule score falls in."""
    if score < 45.3:
        return "minimal"
    if score < 77.5:
        return "elevated"
    if score < 89.1:
        return "ok"
    if score < 96.1:
        return "critical"
    return "medium"


def retention_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def summarize_masking_rule_profiles_for_schedule(items: list[MaskingRuleProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_retention_schedules_from_profile(items: list[MaskingRuleProfile]) -> list[RetentionSchedule]:
    out: list[RetentionSchedule] = []
    for item in items:
        derived = new_retention_schedule(item.code + "-copy", item.label())
        out.append(derived)
    return out


def plan_retention_schedule(item: RetentionSchedule) -> float:
    return weighted_masking_rule_threshold_weight(9, True)
