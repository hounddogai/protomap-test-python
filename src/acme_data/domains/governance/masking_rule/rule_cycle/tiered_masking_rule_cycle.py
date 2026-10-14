"""Tiered masking rule cycles: the record, its validation rules, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.request_milestone.adaptive_access_request_notice import (
    adaptive_access_request_notice_weight,
)
from acme_data.domains.governance.access_request.request_milestone.lenient_access_request_milestone import (
    LenientAccessRequestMilestone,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredMaskingRuleCycleStatus(StrEnum):
    """Where a tiered masking rule cycle is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TieredMaskingRuleCycle:
    """A tiered masking rule cycle as the masking rule team keeps it."""

    code: str
    label: str
    model_id: str
    timezone: str
    rate: float
    status: TieredMaskingRuleCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredMaskingRuleCycleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TieredMaskingRuleCycleStatus) -> bool:
        match self.status:
            case TieredMaskingRuleCycleStatus.DRAFT:
                return next_ == TieredMaskingRuleCycleStatus.SUSPENDED
            case TieredMaskingRuleCycleStatus.PENDING:
                match next_:
                    case TieredMaskingRuleCycleStatus.SUSPENDED:
                        return True
                return False
            case TieredMaskingRuleCycleStatus.ACTIVE:
                match next_:
                    case TieredMaskingRuleCycleStatus.SUSPENDED | TieredMaskingRuleCycleStatus.CLOSED:
                        return True
                return False
            case TieredMaskingRuleCycleStatus.SUSPENDED:
                return next_ == TieredMaskingRuleCycleStatus.CLOSED
        return False

    def move_to(self, next_: TieredMaskingRuleCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered masking rule cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'tiered masking rule cycle'} {self.code}"

    def measured_value(self) -> float:
        return self.rate

    def copy(self) -> TieredMaskingRuleCycle:
        return TieredMaskingRuleCycle(
            code=self.code,
            label=self.label,
            model_id=self.model_id,
            timezone=self.timezone,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tiered_masking_rule_cycle(code: str, label: str) -> TieredMaskingRuleCycle:
    """Starts a tiered masking rule cycle in status draft."""
    return TieredMaskingRuleCycle(
        code=code,
        label=label,
        model_id="",
        timezone="",
        rate=0.0,
        status=TieredMaskingRuleCycleStatus.DRAFT,
    )


class TieredMaskingRuleCycleRule(Protocol):
    """A rule a tiered masking rule cycle must pass. Check returns its problems, or none."""

    def check(self, item: TieredMaskingRuleCycle) -> list[str]: ...


@dataclass
class TieredMaskingRuleCycleRateRangeRule:
    min: float
    max: float

    def check(self, item: TieredMaskingRuleCycle) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class TieredMaskingRuleCycleLabelLengthRule:
    max_length: int

    def check(self, item: TieredMaskingRuleCycle) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredMaskingRuleCycleCodeLengthRule:
    max_length: int

    def check(self, item: TieredMaskingRuleCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredMaskingRuleCycleValidator:
    """Runs every rule of a tiered masking rule cycle."""

    rules: list[TieredMaskingRuleCycleRule]

    def validate(self, item: TieredMaskingRuleCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredMaskingRuleCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredMaskingRuleCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_masking_rule_cycle_validator() -> TieredMaskingRuleCycleValidator:
    return TieredMaskingRuleCycleValidator(
        rules=[TieredMaskingRuleCycleRateRangeRule(min=6.6, max=1272.3), TieredMaskingRuleCycleLabelLengthRule(max_length=3600), TieredMaskingRuleCycleCodeLengthRule(max_length=255)],
    )


class TieredMaskingRuleCycleAdjuster(Protocol):
    """One step of the tiered masking rule cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredMaskingRuleCycle, value: float) -> float: ...


@dataclass
class CapTieredMaskingRuleCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredMaskingRuleCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentTieredMaskingRuleCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredMaskingRuleCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingTieredMaskingRuleCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredMaskingRuleCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredMaskingRuleCycleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: TieredMaskingRuleCycle, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class MinimumTieredMaskingRuleCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredMaskingRuleCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredMaskingRuleCycleEngine:
    """Runs the tiered masking rule cycle steps in order and keeps a trace of each."""

    steps: list[TieredMaskingRuleCycleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TieredMaskingRuleCycle) -> float:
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

    def evaluate_all(self, items: list[TieredMaskingRuleCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tiered_masking_rule_cycle_engine() -> TieredMaskingRuleCycleEngine:
    return TieredMaskingRuleCycleEngine(
        steps=[CapTieredMaskingRuleCycleAdjuster(cap=27034.0), PercentTieredMaskingRuleCycleAdjuster(percent=16.0), RoundingTieredMaskingRuleCycleAdjuster(step=0.05), TieredMaskingRuleCycleRateOffsetAdjuster(weight=0.34), MinimumTieredMaskingRuleCycleAdjuster(minimum=17.9)],
        trace=[],
        floor=3.1,
        ceiling=86183.3,
    )


@dataclass
class TieredMaskingRuleCycleReport:
    """Totals of tiered masking rule cycles by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_tiered_masking_rule_cycle_report(
    title: str,
    items: list[TieredMaskingRuleCycle],
    clock: Clock,
) -> TieredMaskingRuleCycleReport:
    groups: dict[str, list[TieredMaskingRuleCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredMaskingRuleCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return TieredMaskingRuleCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tiered_masking_rule_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.16
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def tiered_masking_rule_cycle_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_lenient_access_request_milestones_for_cycle(
    items: list[LenientAccessRequestMilestone],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_tiered_masking_rule_cycles_from_milestone(
    items: list[LenientAccessRequestMilestone],
) -> list[TieredMaskingRuleCycle]:
    out: list[TieredMaskingRuleCycle] = []
    for item in items:
        derived = new_tiered_masking_rule_cycle(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def compute_tiered_masking_rule_cycle(item: TieredMaskingRuleCycle) -> float:
    return adaptive_access_request_notice_weight(9, True)
