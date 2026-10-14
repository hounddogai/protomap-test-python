"""Rule set schedules: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RuleSetScheduleStatus(StrEnum):
    """Where a rule set schedule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RuleSetSchedule:
    """The record of a rule set schedule and its current status."""

    code: str
    name: str
    threshold: float
    partition: str
    pinned: bool
    starts_at: int
    status: RuleSetScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetScheduleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RuleSetScheduleStatus) -> bool:
        match self.status:
            case RuleSetScheduleStatus.OPEN:
                return next_ == RuleSetScheduleStatus.IN_REVIEW or next_ == RuleSetScheduleStatus.ARCHIVED
            case RuleSetScheduleStatus.IN_REVIEW:
                return next_ == RuleSetScheduleStatus.RESOLVED or next_ == RuleSetScheduleStatus.ARCHIVED
            case RuleSetScheduleStatus.RESOLVED:
                match next_:
                    case RuleSetScheduleStatus.REOPENED | RuleSetScheduleStatus.ARCHIVED:
                        return True
                return False
            case RuleSetScheduleStatus.REOPENED:
                return next_ == RuleSetScheduleStatus.ARCHIVED
        return False

    def move_to(self, next_: RuleSetScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'rule set schedule'} {self.code}"

    def weighted_value(self) -> float:
        return round(self.threshold - float(self.starts_at), 2)

    def copy(self) -> RuleSetSchedule:
        return RuleSetSchedule(
            code=self.code,
            name=self.name,
            threshold=self.threshold,
            partition=self.partition,
            pinned=self.pinned,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rule_set_schedule(code: str, name: str) -> RuleSetSchedule:
    """Starts a rule set schedule in status open."""
    return RuleSetSchedule(
        code=code,
        name=name,
        threshold=0.0,
        partition="",
        pinned=False,
        starts_at=0,
        status=RuleSetScheduleStatus.OPEN,
    )


class RuleSetScheduleRule(Protocol):
    """A rule a rule set schedule must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetSchedule) -> list[str]: ...


@dataclass
class RuleSetSchedulePartitionLengthRule:
    max_length: int

    def check(self, item: RuleSetSchedule) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetScheduleRequiredCodeRule:
    message: str

    def check(self, item: RuleSetSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetScheduleStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: RuleSetSchedule) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RuleSetScheduleRequiredNameRule:
    message: str

    def check(self, item: RuleSetSchedule) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetScheduleRequiredPartitionRule:
    message: str

    def check(self, item: RuleSetSchedule) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetScheduleCodePrefixRule:
    prefix: str

    def check(self, item: RuleSetSchedule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RuleSetScheduleValidator:
    """Runs every rule of a rule set schedule."""

    rules: list[RuleSetScheduleRule]

    def validate(self, item: RuleSetSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RuleSetSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_schedule_validator() -> RuleSetScheduleValidator:
    return RuleSetScheduleValidator(
        rules=[RuleSetSchedulePartitionLengthRule(max_length=1000), RuleSetScheduleRequiredCodeRule(message="rule set schedule needs an entry"), RuleSetScheduleStartsAtRangeRule(min=32, max=255), RuleSetScheduleRequiredNameRule(message="rule set schedule needs an entry"), RuleSetScheduleRequiredPartitionRule(message="rule set schedule needs this field"), RuleSetScheduleCodePrefixRule(prefix="Q")],
    )


class RuleSetScheduleStep(Protocol):
    """One step of the rule set schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RuleSetSchedule, value: float) -> float: ...


@dataclass
class RoundingRuleSetScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RuleSetSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapRuleSetScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RuleSetSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedRuleSetScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RuleSetSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRuleSetScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RuleSetSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentRuleSetScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RuleSetSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RuleSetScheduleEngine:
    """Runs the rule set schedule steps in order and keeps a trace of each."""

    steps: list[RuleSetScheduleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RuleSetSchedule) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[RuleSetSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rule_set_schedule_engine(flags: Registry) -> RuleSetScheduleEngine:
    return RuleSetScheduleEngine(
        steps=[RoundingRuleSetScheduleAdjuster(step=5.0), CapRuleSetScheduleAdjuster(cap=34546.0), FlaggedRuleSetScheduleAdjuster(flags=flags, flag="rule-set-schedule-capped", percent=8.3), MinimumRuleSetScheduleAdjuster(minimum=6.1), PercentRuleSetScheduleAdjuster(percent=-5.7)],
        trace=[],
        floor=0.2,
        ceiling=7557.1,
    )


@dataclass
class RuleSetScheduleView:
    """How screens and exports show a rule set schedule."""

    code: str
    name: str
    threshold: str
    partition: str
    pinned: str
    starts_at_text: str
    status_label: str


def to_rule_set_schedule_view(item: RuleSetSchedule) -> RuleSetScheduleView:
    return RuleSetScheduleView(
        code=item.code,
        name=item.name,
        threshold=format(item.threshold, ".2f"),
        partition=item.partition,
        pinned=f"{item.pinned}",
        starts_at_text=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_rule_set_schedule_views(items: list[RuleSetSchedule]) -> list[RuleSetScheduleView]:
    views: list[RuleSetScheduleView] = []
    for item in items:
        views.append(to_rule_set_schedule_view(item))
    return views


def sum_rule_set_schedule_view(view: RuleSetScheduleView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_starts_at = int(view.starts_at_text)
    return parsed_threshold + float(parsed_starts_at)


@dataclass
class RuleSetScheduleReport:
    """Totals of rule set schedules by name."""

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


def build_rule_set_schedule_report(title: str, items: list[RuleSetSchedule], clock: Clock) -> RuleSetScheduleReport:
    groups: dict[str, list[RuleSetSchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RuleSetSchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return RuleSetScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rule_set_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 28284.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 28284.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_rule_set_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rule-set-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
