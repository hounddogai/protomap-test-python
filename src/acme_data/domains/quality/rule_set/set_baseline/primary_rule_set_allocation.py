"""Primary rule set allocations: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryRuleSetAllocationStatus(StrEnum):
    """Where a primary rule set allocation is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryRuleSetAllocation:
    """One primary rule set allocation, with what the planners need to act on it."""

    code: str
    name: str
    dataset_id: str
    model_id: str
    locale: str
    freshness_hours: int
    ends_at: int
    owner_team: str
    attempts: int
    starts_at: int
    status: PrimaryRuleSetAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryRuleSetAllocationStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryRuleSetAllocationStatus) -> bool:
        match self.status:
            case PrimaryRuleSetAllocationStatus.OPEN:
                match next_:
                    case PrimaryRuleSetAllocationStatus.REOPENED:
                        return True
                return False
            case PrimaryRuleSetAllocationStatus.IN_REVIEW:
                match next_:
                    case PrimaryRuleSetAllocationStatus.REOPENED:
                        return True
                return False
            case PrimaryRuleSetAllocationStatus.RESOLVED:
                return next_ == PrimaryRuleSetAllocationStatus.REOPENED
            case PrimaryRuleSetAllocationStatus.REOPENED:
                return next_ == PrimaryRuleSetAllocationStatus.ARCHIVED
        return False

    def move_to(self, next_: PrimaryRuleSetAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary rule set allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_value(self) -> float:
        return round(float(self.ends_at) - float(self.starts_at), 2)

    def copy(self) -> PrimaryRuleSetAllocation:
        return PrimaryRuleSetAllocation(
            code=self.code,
            name=self.name,
            dataset_id=self.dataset_id,
            model_id=self.model_id,
            locale=self.locale,
            freshness_hours=self.freshness_hours,
            ends_at=self.ends_at,
            owner_team=self.owner_team,
            attempts=self.attempts,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_primary_rule_set_allocation(code: str, name: str) -> PrimaryRuleSetAllocation:
    """Starts a primary rule set allocation in status open."""
    return PrimaryRuleSetAllocation(
        code=code,
        name=name,
        dataset_id="",
        model_id="",
        locale="",
        freshness_hours=0,
        ends_at=0,
        owner_team="",
        attempts=0,
        starts_at=0,
        status=PrimaryRuleSetAllocationStatus.OPEN,
    )


class PrimaryRuleSetAllocationRule(Protocol):
    """A rule a primary rule set allocation must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryRuleSetAllocation) -> list[str]: ...


@dataclass
class PrimaryRuleSetAllocationEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryRuleSetAllocation) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryRuleSetAllocationCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryRuleSetAllocation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryRuleSetAllocationRequiredDatasetIdRule:
    message: str

    def check(self, item: PrimaryRuleSetAllocation) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryRuleSetAllocationAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryRuleSetAllocation) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryRuleSetAllocationValidator:
    """Runs every rule of a primary rule set allocation."""

    rules: list[PrimaryRuleSetAllocationRule]

    def validate(self, item: PrimaryRuleSetAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryRuleSetAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryRuleSetAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_rule_set_allocation_validator() -> PrimaryRuleSetAllocationValidator:
    return PrimaryRuleSetAllocationValidator(
        rules=[PrimaryRuleSetAllocationEndsAtRangeRule(min=120, max=255), PrimaryRuleSetAllocationCodeLengthRule(max_length=64), PrimaryRuleSetAllocationRequiredDatasetIdRule(message="primary rule set allocation needs an entry"), PrimaryRuleSetAllocationAttemptsRangeRule(min=3600, max=3600)],
    )


class PrimaryRuleSetAllocationModifier(Protocol):
    """One step of the primary rule set allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryRuleSetAllocation, value: float) -> float: ...


@dataclass
class CapPrimaryRuleSetAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryRuleSetAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumPrimaryRuleSetAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryRuleSetAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LocalePrimaryRuleSetAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: PrimaryRuleSetAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentPrimaryRuleSetAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryRuleSetAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedPrimaryRuleSetAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryRuleSetAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryRuleSetAllocationEngine:
    """Runs the primary rule set allocation steps in order and keeps a trace of each."""

    steps: list[PrimaryRuleSetAllocationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryRuleSetAllocation) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[PrimaryRuleSetAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_rule_set_allocation_engine(flags: Registry) -> PrimaryRuleSetAllocationEngine:
    return PrimaryRuleSetAllocationEngine(
        steps=[CapPrimaryRuleSetAllocationAdjuster(cap=6170.0), MinimumPrimaryRuleSetAllocationAdjuster(minimum=6.9), LocalePrimaryRuleSetAllocationAdjuster(factors={"central": 1.04, "retail": 1.0, "west": 0.72}), PercentPrimaryRuleSetAllocationAdjuster(percent=20.1), FlaggedPrimaryRuleSetAllocationAdjuster(flags=flags, flag="primary-rule-set-allocation-capped", percent=-5.1)],
        trace=[],
        floor=2.7,
        ceiling=46936.7,
    )


@dataclass
class PrimaryRuleSetAllocationReport:
    """Totals of primary rule set allocations by locale."""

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


def build_primary_rule_set_allocation_report(
    title: str,
    items: list[PrimaryRuleSetAllocation],
    clock: Clock,
) -> PrimaryRuleSetAllocationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryRuleSetAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_primary_rule_set_allocation_code(code: str) -> str:
    """Puts a primary rule set allocation code in its canonical PRSA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PRSA-"):
        return clean
    return f"PRSA-{clean.replace(' ', '-')}"


def probe_primary_rule_set_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-rule-set-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
