"""Batched partition plan milestones: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedPartitionPlanMilestoneStatus(StrEnum):
    """Where a batched partition plan milestone is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BatchedPartitionPlanMilestone:
    """A batched partition plan milestone. Its code is unique within a tenant."""

    code: str
    name: str
    currency: str
    threshold: float
    notes: str
    limit: int
    capacity: int
    row_count: int
    pinned: bool
    description: str
    status: BatchedPartitionPlanMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedPartitionPlanMilestoneStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedPartitionPlanMilestoneStatus) -> bool:
        match self.status:
            case BatchedPartitionPlanMilestoneStatus.CREATED:
                return next_ == BatchedPartitionPlanMilestoneStatus.VALIDATED or next_ == BatchedPartitionPlanMilestoneStatus.RETIRED
            case BatchedPartitionPlanMilestoneStatus.VALIDATED:
                match next_:
                    case BatchedPartitionPlanMilestoneStatus.PUBLISHED | BatchedPartitionPlanMilestoneStatus.RETIRED:
                        return True
                return False
            case BatchedPartitionPlanMilestoneStatus.PUBLISHED:
                return next_ == BatchedPartitionPlanMilestoneStatus.RETIRED
        return False

    def move_to(self, next_: BatchedPartitionPlanMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched partition plan milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_volume(self) -> float:
        return round(float(self.capacity) * float(self.row_count), 2)

    def copy(self) -> BatchedPartitionPlanMilestone:
        return BatchedPartitionPlanMilestone(
            code=self.code,
            name=self.name,
            currency=self.currency,
            threshold=self.threshold,
            notes=self.notes,
            limit=self.limit,
            capacity=self.capacity,
            row_count=self.row_count,
            pinned=self.pinned,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_partition_plan_milestone(code: str, name: str) -> BatchedPartitionPlanMilestone:
    """Starts a batched partition plan milestone in status created."""
    return BatchedPartitionPlanMilestone(
        code=code,
        name=name,
        currency="",
        threshold=0.0,
        notes="",
        limit=0,
        capacity=0,
        row_count=0,
        pinned=False,
        description="",
        status=BatchedPartitionPlanMilestoneStatus.CREATED,
    )


class BatchedPartitionPlanMilestoneRule(Protocol):
    """A rule a batched partition plan milestone must pass. Check returns its problems, or none."""

    def check(self, item: BatchedPartitionPlanMilestone) -> list[str]: ...


@dataclass
class BatchedPartitionPlanMilestoneNameLengthRule:
    max_length: int

    def check(self, item: BatchedPartitionPlanMilestone) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedPartitionPlanMilestoneRequiredCodeRule:
    message: str

    def check(self, item: BatchedPartitionPlanMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedPartitionPlanMilestoneRequiredCurrencyRule:
    message: str

    def check(self, item: BatchedPartitionPlanMilestone) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedPartitionPlanMilestoneCurrencyLengthRule:
    max_length: int

    def check(self, item: BatchedPartitionPlanMilestone) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedPartitionPlanMilestoneRowCountRangeRule:
    min: int
    max: int

    def check(self, item: BatchedPartitionPlanMilestone) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedPartitionPlanMilestoneRequiredNotesRule:
    message: str

    def check(self, item: BatchedPartitionPlanMilestone) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedPartitionPlanMilestoneValidator:
    """Runs every rule of a batched partition plan milestone."""

    rules: list[BatchedPartitionPlanMilestoneRule]

    def validate(self, item: BatchedPartitionPlanMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedPartitionPlanMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedPartitionPlanMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_partition_plan_milestone_validator() -> BatchedPartitionPlanMilestoneValidator:
    return BatchedPartitionPlanMilestoneValidator(
        rules=[BatchedPartitionPlanMilestoneNameLengthRule(max_length=1000), BatchedPartitionPlanMilestoneRequiredCodeRule(message="batched partition plan milestone needs a value"), BatchedPartitionPlanMilestoneRequiredCurrencyRule(message="batched partition plan milestone needs this field"), BatchedPartitionPlanMilestoneCurrencyLengthRule(max_length=86400), BatchedPartitionPlanMilestoneRowCountRangeRule(min=1000, max=3600), BatchedPartitionPlanMilestoneRequiredNotesRule(message="batched partition plan milestone needs a value")],
    )


class BatchedPartitionPlanMilestoneAdjuster(Protocol):
    """One step of the batched partition plan milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedPartitionPlanMilestone, value: float) -> float: ...


@dataclass
class TieredBatchedPartitionPlanMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedPartitionPlanMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumBatchedPartitionPlanMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedPartitionPlanMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapBatchedPartitionPlanMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedPartitionPlanMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedBatchedPartitionPlanMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedPartitionPlanMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingBatchedPartitionPlanMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedPartitionPlanMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameBatchedPartitionPlanMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: BatchedPartitionPlanMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BatchedPartitionPlanMilestoneEngine:
    """Runs the batched partition plan milestone steps in order and keeps a trace of each."""

    steps: list[BatchedPartitionPlanMilestoneAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BatchedPartitionPlanMilestone) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[BatchedPartitionPlanMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_batched_partition_plan_milestone_engine(flags: Registry) -> BatchedPartitionPlanMilestoneEngine:
    return BatchedPartitionPlanMilestoneEngine(
        steps=[TieredBatchedPartitionPlanMilestoneAdjuster(bounds=[5238.0, 5488.0, 6750.0], rates=[0.94, 0.95, 1.18]), MinimumBatchedPartitionPlanMilestoneAdjuster(minimum=41.3), CapBatchedPartitionPlanMilestoneAdjuster(cap=11009.0), FlaggedBatchedPartitionPlanMilestoneAdjuster(flags=flags, flag="batched-partition-plan-milestone-pending", percent=9.6), RoundingBatchedPartitionPlanMilestoneAdjuster(step=5.0), NameBatchedPartitionPlanMilestoneAdjuster(factors={"central": 1.17, "south": 1.1, "east": 0.72})],
        trace=[],
        floor=2.5,
        ceiling=33465.6,
    )


@dataclass
class BatchedPartitionPlanMilestoneReport:
    """Totals of batched partition plan milestones by name."""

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


def build_batched_partition_plan_milestone_report(
    title: str,
    items: list[BatchedPartitionPlanMilestone],
    clock: Clock,
) -> BatchedPartitionPlanMilestoneReport:
    groups: dict[str, list[BatchedPartitionPlanMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedPartitionPlanMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return BatchedPartitionPlanMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def batched_partition_plan_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 30203.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 30203.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_batched_partition_plan_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
