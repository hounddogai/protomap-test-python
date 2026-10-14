"""Tag policy metrics: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TagPolicyMetricStatus(StrEnum):
    """Where a tag policy metric is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TagPolicyMetric:
    """A tag policy metric as the tag policy team keeps it."""

    code: str
    name: str
    ends_at: int
    active: bool
    unit: str
    status: TagPolicyMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyMetricStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TagPolicyMetricStatus) -> bool:
        match self.status:
            case TagPolicyMetricStatus.IDLE:
                match next_:
                    case TagPolicyMetricStatus.READY | TagPolicyMetricStatus.DRAINING:
                        return True
                return False
            case TagPolicyMetricStatus.WARMING:
                match next_:
                    case TagPolicyMetricStatus.DRAINING | TagPolicyMetricStatus.STOPPED:
                        return True
                return False
            case TagPolicyMetricStatus.READY:
                return next_ == TagPolicyMetricStatus.STOPPED
            case TagPolicyMetricStatus.DRAINING:
                return next_ == TagPolicyMetricStatus.STOPPED
        return False

    def move_to(self, next_: TagPolicyMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'tag policy metric'} {self.code}"

    def measured_value(self) -> float:
        return float(self.ends_at)

    def copy(self) -> TagPolicyMetric:
        return TagPolicyMetric(
            code=self.code,
            name=self.name,
            ends_at=self.ends_at,
            active=self.active,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_tag_policy_metric(code: str, name: str) -> TagPolicyMetric:
    """Starts a tag policy metric in status idle."""
    return TagPolicyMetric(
        code=code,
        name=name,
        ends_at=0,
        active=False,
        unit="",
        status=TagPolicyMetricStatus.IDLE,
    )


class TagPolicyMetricRule(Protocol):
    """A rule a tag policy metric must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicyMetric) -> list[str]: ...


@dataclass
class TagPolicyMetricCodeLengthRule:
    max_length: int

    def check(self, item: TagPolicyMetric) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyMetricRequiredCodeRule:
    message: str

    def check(self, item: TagPolicyMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicyMetricNameLengthRule:
    max_length: int

    def check(self, item: TagPolicyMetric) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyMetricUnitLengthRule:
    max_length: int

    def check(self, item: TagPolicyMetric) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyMetricRequiredUnitRule:
    message: str

    def check(self, item: TagPolicyMetric) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicyMetricAllowedNameRule:
    allowed: list[str]

    def check(self, item: TagPolicyMetric) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is expired"]
        return []


@dataclass
class TagPolicyMetricValidator:
    """Runs every rule of a tag policy metric."""

    rules: list[TagPolicyMetricRule]

    def validate(self, item: TagPolicyMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TagPolicyMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicyMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_metric_validator() -> TagPolicyMetricValidator:
    return TagPolicyMetricValidator(
        rules=[TagPolicyMetricCodeLengthRule(max_length=32), TagPolicyMetricRequiredCodeRule(message="tag policy metric needs a value"), TagPolicyMetricNameLengthRule(max_length=3600), TagPolicyMetricUnitLengthRule(max_length=86400), TagPolicyMetricRequiredUnitRule(message="tag policy metric needs a value"), TagPolicyMetricAllowedNameRule(allowed=["global", "scheduled"])],
    )


class TagPolicyMetricModifier(Protocol):
    """One step of the tag policy metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TagPolicyMetric, value: float) -> float: ...


@dataclass
class PercentTagPolicyMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TagPolicyMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitTagPolicyMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: TagPolicyMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapTagPolicyMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TagPolicyMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingTagPolicyMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TagPolicyMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedTagPolicyMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TagPolicyMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TagPolicyMetricEngine:
    """Runs the tag policy metric steps in order and keeps a trace of each."""

    steps: list[TagPolicyMetricModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TagPolicyMetric) -> float:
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

    def evaluate_all(self, items: list[TagPolicyMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tag_policy_metric_engine(flags: Registry) -> TagPolicyMetricEngine:
    return TagPolicyMetricEngine(
        steps=[PercentTagPolicyMetricAdjuster(percent=9.3), UnitTagPolicyMetricAdjuster(factors={"central": 1.12, "west": 1.38, "online": 1.33}), CapTagPolicyMetricAdjuster(cap=20118.0), RoundingTagPolicyMetricAdjuster(step=1.0), FlaggedTagPolicyMetricAdjuster(flags=flags, flag="tag-policy-metric-pending", percent=-7.7)],
        trace=[],
        floor=0.1,
        ceiling=91074.3,
    )


@dataclass
class TagPolicyMetricReport:
    """Totals of tag policy metrics by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_tag_policy_metric_report(title: str, items: list[TagPolicyMetric], clock: Clock) -> TagPolicyMetricReport:
    groups: dict[str, list[TagPolicyMetric]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TagPolicyMetric] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return TagPolicyMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tag_policy_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def tag_policy_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 21214.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 21214.0:
            break
        spent += amount
        accepted += 1
    return accepted
