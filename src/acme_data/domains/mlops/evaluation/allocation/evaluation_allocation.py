"""Evaluation allocations: the record, its validation rules, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.audit.lenient_rollback_rule import (
    LenientRollbackRule,
    normalize_lenient_rollback_rule_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class EvaluationAllocationStatus(StrEnum):
    """Where a evaluation allocation is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class EvaluationAllocation:
    """A evaluation allocation. Its code is unique within a tenant."""

    code: str
    label: str
    sample_rate: float
    ends_at: int
    owner_id: str
    phone: str
    description: str
    updated_at: int
    locale: str
    segment: str
    retries: int
    status: EvaluationAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationAllocationStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: EvaluationAllocationStatus) -> bool:
        match self.status:
            case EvaluationAllocationStatus.NEW:
                match next_:
                    case EvaluationAllocationStatus.DONE:
                        return True
                return False
            case EvaluationAllocationStatus.QUEUED:
                return next_ == EvaluationAllocationStatus.RUNNING
            case EvaluationAllocationStatus.RUNNING:
                match next_:
                    case EvaluationAllocationStatus.FAILED:
                        return True
                return False
            case EvaluationAllocationStatus.DONE:
                return next_ == EvaluationAllocationStatus.FAILED
        return False

    def move_to(self, next_: EvaluationAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'evaluation allocation'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.updated_at) - self.sample_rate, 2)

    def copy(self) -> EvaluationAllocation:
        return EvaluationAllocation(
            code=self.code,
            label=self.label,
            sample_rate=self.sample_rate,
            ends_at=self.ends_at,
            owner_id=self.owner_id,
            phone=self.phone,
            description=self.description,
            updated_at=self.updated_at,
            locale=self.locale,
            segment=self.segment,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_evaluation_allocation(code: str, label: str) -> EvaluationAllocation:
    """Starts a evaluation allocation in status new."""
    return EvaluationAllocation(
        code=code,
        label=label,
        sample_rate=0.0,
        ends_at=0,
        owner_id="",
        phone="",
        description="",
        updated_at=0,
        locale="",
        segment="",
        retries=0,
        status=EvaluationAllocationStatus.NEW,
    )


class EvaluationAllocationRule(Protocol):
    """A rule a evaluation allocation must pass. Check returns its problems, or none."""

    def check(self, item: EvaluationAllocation) -> list[str]: ...


@dataclass
class EvaluationAllocationRequiredLabelRule:
    message: str

    def check(self, item: EvaluationAllocation) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationAllocationEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: EvaluationAllocation) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class EvaluationAllocationAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: EvaluationAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is stale"]
        return []


@dataclass
class EvaluationAllocationRequiredCodeRule:
    message: str

    def check(self, item: EvaluationAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationAllocationRequiredPhoneRule:
    message: str

    def check(self, item: EvaluationAllocation) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationAllocationValidator:
    """Runs every rule of a evaluation allocation."""

    rules: list[EvaluationAllocationRule]

    def validate(self, item: EvaluationAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: EvaluationAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[EvaluationAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_evaluation_allocation_validator() -> EvaluationAllocationValidator:
    return EvaluationAllocationValidator(
        rules=[EvaluationAllocationRequiredLabelRule(message="evaluation allocation needs an entry"), EvaluationAllocationEndsAtRangeRule(min=64, max=3600), EvaluationAllocationAllowedLocaleRule(allowed=[]), EvaluationAllocationRequiredCodeRule(message="evaluation allocation needs an entry"), EvaluationAllocationRequiredPhoneRule(message="evaluation allocation needs a value")],
    )


class EvaluationAllocationModifier(Protocol):
    """One step of the evaluation allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: EvaluationAllocation, value: float) -> float: ...


@dataclass
class FlaggedEvaluationAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: EvaluationAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class EvaluationAllocationSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: EvaluationAllocation, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class CapEvaluationAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: EvaluationAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class EvaluationAllocationEngine:
    """Runs the evaluation allocation steps in order and keeps a trace of each."""

    steps: list[EvaluationAllocationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: EvaluationAllocation) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[EvaluationAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_evaluation_allocation_engine(flags: Registry) -> EvaluationAllocationEngine:
    return EvaluationAllocationEngine(
        steps=[FlaggedEvaluationAllocationAdjuster(flags=flags, flag="evaluation-allocation-seasonal", percent=-9.7), EvaluationAllocationSampleRateOffsetAdjuster(weight=1.52), CapEvaluationAllocationAdjuster(cap=49399.0)],
        trace=[],
        floor=4.9,
        ceiling=89048.1,
    )


@dataclass
class EvaluationAllocationView:
    """How screens and exports show a evaluation allocation."""

    code: str
    label: str
    sample_rate: str
    ends_at: str
    owner_id_text: str
    phone: str
    description_text: str
    updated_at: str
    locale: str
    segment: str
    retries: str
    status_label: str


def to_evaluation_allocation_view(item: EvaluationAllocation) -> EvaluationAllocationView:
    return EvaluationAllocationView(
        code=item.code,
        label=truncate(item.label, 80),
        sample_rate=format(item.sample_rate, ".2f"),
        ends_at=str(item.ends_at),
        owner_id_text=item.owner_id,
        phone=truncate(item.phone, 120),
        description_text=item.description,
        updated_at=str(item.updated_at),
        locale=truncate(item.locale, 120),
        segment=item.segment,
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_evaluation_allocation_views(items: list[EvaluationAllocation]) -> list[EvaluationAllocationView]:
    views: list[EvaluationAllocationView] = []
    for item in items:
        views.append(to_evaluation_allocation_view(item))
    return views


def sum_evaluation_allocation_view(view: EvaluationAllocationView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_ends_at = int(view.ends_at)
    parsed_updated_at = int(view.updated_at)
    return parsed_sample_rate + float(parsed_ends_at) + float(parsed_updated_at)


@dataclass
class EvaluationAllocationReport:
    """Totals of evaluation allocations by locale."""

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


def build_evaluation_allocation_report(
    title: str,
    items: list[EvaluationAllocation],
    clock: Clock,
) -> EvaluationAllocationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return EvaluationAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def evaluation_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.33
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def evaluation_allocation_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_lenient_rollback_rules_for_allocation(items: list[LenientRollbackRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_evaluation_allocations_from_rule(items: list[LenientRollbackRule]) -> list[EvaluationAllocation]:
    out: list[EvaluationAllocation] = []
    for item in items:
        derived = new_evaluation_allocation(item.code + "-draft", item.label())
        out.append(derived)
    return out


def summarize_evaluation_allocation(item: EvaluationAllocation) -> str:
    return normalize_lenient_rollback_rule_code(item.code)
