"""Scheduled mapping plans: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class ScheduledMappingPlanStatus(StrEnum):
    """Where a scheduled mapping plan is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledMappingPlan:
    """A scheduled mapping plan as the mapping team keeps it."""

    code: str
    label: str
    sample_rate: float
    segment: str
    attempts: int
    locale: str
    ends_at: int
    freshness_hours: int
    priority: int
    starts_at: int
    status: ScheduledMappingPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledMappingPlanStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledMappingPlanStatus) -> bool:
        match self.status:
            case ScheduledMappingPlanStatus.DRAFT:
                match next_:
                    case ScheduledMappingPlanStatus.CLOSED:
                        return True
                return False
            case ScheduledMappingPlanStatus.PENDING:
                return next_ == ScheduledMappingPlanStatus.SUSPENDED or next_ == ScheduledMappingPlanStatus.CLOSED
            case ScheduledMappingPlanStatus.ACTIVE:
                match next_:
                    case ScheduledMappingPlanStatus.SUSPENDED:
                        return True
                return False
            case ScheduledMappingPlanStatus.SUSPENDED:
                match next_:
                    case ScheduledMappingPlanStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledMappingPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled mapping plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_total(self) -> float:
        return round(float(self.starts_at) - float(self.attempts), 2)

    def copy(self) -> ScheduledMappingPlan:
        return ScheduledMappingPlan(
            code=self.code,
            label=self.label,
            sample_rate=self.sample_rate,
            segment=self.segment,
            attempts=self.attempts,
            locale=self.locale,
            ends_at=self.ends_at,
            freshness_hours=self.freshness_hours,
            priority=self.priority,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_scheduled_mapping_plan(code: str, label: str) -> ScheduledMappingPlan:
    """Starts a scheduled mapping plan in status draft."""
    return ScheduledMappingPlan(
        code=code,
        label=label,
        sample_rate=0.0,
        segment="",
        attempts=0,
        locale="",
        ends_at=0,
        freshness_hours=0,
        priority=0,
        starts_at=0,
        status=ScheduledMappingPlanStatus.DRAFT,
    )


class ScheduledMappingPlanRule(Protocol):
    """A rule a scheduled mapping plan must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledMappingPlan) -> list[str]: ...


@dataclass
class ScheduledMappingPlanRequiredSegmentRule:
    message: str

    def check(self, item: ScheduledMappingPlan) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledMappingPlanWindowRule:
    max_span: int

    def check(self, item: ScheduledMappingPlan) -> list[str]:
        if item.starts_at > item.ends_at:
            return ["starts at is after ends at"]
        if self.max_span > 0 and item.ends_at - item.starts_at > self.max_span:
            return [f"spans more than {self.max_span} seconds"]
        return []


@dataclass
class ScheduledMappingPlanAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledMappingPlan) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledMappingPlanCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledMappingPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledMappingPlanSegmentLengthRule:
    max_length: int

    def check(self, item: ScheduledMappingPlan) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledMappingPlanValidator:
    """Runs every rule of a scheduled mapping plan."""

    rules: list[ScheduledMappingPlanRule]

    def validate(self, item: ScheduledMappingPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledMappingPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledMappingPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_mapping_plan_validator() -> ScheduledMappingPlanValidator:
    return ScheduledMappingPlanValidator(
        rules=[ScheduledMappingPlanRequiredSegmentRule(message="scheduled mapping plan needs a value"), ScheduledMappingPlanWindowRule(max_span=3600), ScheduledMappingPlanAttemptsRangeRule(min=16, max=120), ScheduledMappingPlanCodePrefixRule(prefix="REF"), ScheduledMappingPlanSegmentLengthRule(max_length=80)],
    )


class ScheduledMappingPlanStep(Protocol):
    """One step of the scheduled mapping plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledMappingPlan, value: float) -> float: ...


@dataclass
class SegmentScheduledMappingPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: ScheduledMappingPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumScheduledMappingPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledMappingPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapScheduledMappingPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledMappingPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ScheduledMappingPlanPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: ScheduledMappingPlan, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class FlaggedScheduledMappingPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledMappingPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingScheduledMappingPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledMappingPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ScheduledMappingPlanEngine:
    """Runs the scheduled mapping plan steps in order and keeps a trace of each."""

    steps: list[ScheduledMappingPlanStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledMappingPlan) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[ScheduledMappingPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_mapping_plan_engine(flags: Registry) -> ScheduledMappingPlanEngine:
    return ScheduledMappingPlanEngine(
        steps=[SegmentScheduledMappingPlanAdjuster(factors={"central": 0.94, "south": 1.28}), MinimumScheduledMappingPlanAdjuster(minimum=48.9), CapScheduledMappingPlanAdjuster(cap=29480.0), ScheduledMappingPlanPriorityOffsetAdjuster(weight=1.0), FlaggedScheduledMappingPlanAdjuster(flags=flags, flag="scheduled-mapping-plan-batched", percent=-4.5), RoundingScheduledMappingPlanAdjuster(step=0.25)],
        trace=[],
        floor=2.1,
        ceiling=57692.4,
    )


@dataclass
class ScheduledMappingPlanView:
    """How screens and exports show a scheduled mapping plan."""

    code: str
    label: str
    sample_rate_text: str
    segment: str
    attempts_text: str
    locale_text: str
    ends_at_text: str
    freshness_hours: str
    priority: str
    starts_at: str
    status_label: str


def to_scheduled_mapping_plan_view(item: ScheduledMappingPlan) -> ScheduledMappingPlanView:
    return ScheduledMappingPlanView(
        code=truncate(item.code, 64),
        label=item.label,
        sample_rate_text=format(item.sample_rate, ".2f"),
        segment=item.segment,
        attempts_text=str(item.attempts),
        locale_text=item.locale,
        ends_at_text=str(item.ends_at),
        freshness_hours=str(item.freshness_hours),
        priority=str(item.priority),
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_mapping_plan_views(items: list[ScheduledMappingPlan]) -> list[ScheduledMappingPlanView]:
    views: list[ScheduledMappingPlanView] = []
    for item in items:
        views.append(to_scheduled_mapping_plan_view(item))
    return views


def sum_scheduled_mapping_plan_view(view: ScheduledMappingPlanView) -> float:
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_attempts = int(view.attempts_text)
    parsed_ends_at = int(view.ends_at_text)
    return parsed_sample_rate + float(parsed_attempts) + float(parsed_ends_at)


def merge_scheduled_mapping_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_mapping_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.48
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_scheduled_mapping_plan_code(code: str) -> str:
    """Puts a scheduled mapping plan code in its canonical SMP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SMP-"):
        return clean
    return f"SMP-{clean.replace(' ', '-')}"
