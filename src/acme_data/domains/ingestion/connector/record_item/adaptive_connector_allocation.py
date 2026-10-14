"""Adaptive connector allocations: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveConnectorAllocationStatus(StrEnum):
    """Where a adaptive connector allocation is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AdaptiveConnectorAllocation:
    """A adaptive connector allocation as the connector team keeps it."""

    code: str
    name: str
    partition: str
    description: str
    row_count: int
    dataset_id: str
    segment: str
    external_ref: str
    status: AdaptiveConnectorAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveConnectorAllocationStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AdaptiveConnectorAllocationStatus) -> bool:
        match self.status:
            case AdaptiveConnectorAllocationStatus.PROPOSED:
                return next_ == AdaptiveConnectorAllocationStatus.WITHDRAWN
            case AdaptiveConnectorAllocationStatus.APPROVED:
                match next_:
                    case AdaptiveConnectorAllocationStatus.WITHDRAWN:
                        return True
                return False
            case AdaptiveConnectorAllocationStatus.REJECTED:
                return next_ == AdaptiveConnectorAllocationStatus.WITHDRAWN
        return False

    def move_to(self, next_: AdaptiveConnectorAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive connector allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'adaptive connector allocation'} {self.code}"

    def measured_value(self) -> float:
        return float(self.row_count)

    def copy(self) -> AdaptiveConnectorAllocation:
        return AdaptiveConnectorAllocation(
            code=self.code,
            name=self.name,
            partition=self.partition,
            description=self.description,
            row_count=self.row_count,
            dataset_id=self.dataset_id,
            segment=self.segment,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_adaptive_connector_allocation(code: str, name: str) -> AdaptiveConnectorAllocation:
    """Starts a adaptive connector allocation in status proposed."""
    return AdaptiveConnectorAllocation(
        code=code,
        name=name,
        partition="",
        description="",
        row_count=0,
        dataset_id="",
        segment="",
        external_ref="",
        status=AdaptiveConnectorAllocationStatus.PROPOSED,
    )


class AdaptiveConnectorAllocationRule(Protocol):
    """A rule a adaptive connector allocation must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveConnectorAllocation) -> list[str]: ...


@dataclass
class AdaptiveConnectorAllocationPartitionLengthRule:
    max_length: int

    def check(self, item: AdaptiveConnectorAllocation) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveConnectorAllocationDescriptionLengthRule:
    max_length: int

    def check(self, item: AdaptiveConnectorAllocation) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveConnectorAllocationCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveConnectorAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveConnectorAllocationRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveConnectorAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveConnectorAllocationValidator:
    """Runs every rule of a adaptive connector allocation."""

    rules: list[AdaptiveConnectorAllocationRule]

    def validate(self, item: AdaptiveConnectorAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveConnectorAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveConnectorAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_connector_allocation_validator() -> AdaptiveConnectorAllocationValidator:
    return AdaptiveConnectorAllocationValidator(
        rules=[AdaptiveConnectorAllocationPartitionLengthRule(max_length=80), AdaptiveConnectorAllocationDescriptionLengthRule(max_length=3600), AdaptiveConnectorAllocationCodePrefixRule(prefix="REF"), AdaptiveConnectorAllocationRequiredCodeRule(message="adaptive connector allocation needs an entry")],
    )


class AdaptiveConnectorAllocationModifier(Protocol):
    """One step of the adaptive connector allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveConnectorAllocation, value: float) -> float: ...


@dataclass
class SegmentAdaptiveConnectorAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: AdaptiveConnectorAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AdaptiveConnectorAllocationRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: AdaptiveConnectorAllocation, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class PercentAdaptiveConnectorAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveConnectorAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveConnectorAllocationEngine:
    """Runs the adaptive connector allocation steps in order and keeps a trace of each."""

    steps: list[AdaptiveConnectorAllocationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveConnectorAllocation) -> float:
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

    def evaluate_all(self, items: list[AdaptiveConnectorAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_connector_allocation_engine() -> AdaptiveConnectorAllocationEngine:
    return AdaptiveConnectorAllocationEngine(
        steps=[SegmentAdaptiveConnectorAllocationAdjuster(factors={"retail": 1.21, "north": 0.95, "west": 0.89}), AdaptiveConnectorAllocationRowCountOffsetAdjuster(weight=1.81), PercentAdaptiveConnectorAllocationAdjuster(percent=-1.8)],
        trace=[],
        floor=4.8,
        ceiling=56374.2,
    )


@dataclass
class AdaptiveConnectorAllocationReport:
    """Totals of adaptive connector allocations by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_adaptive_connector_allocation_report(
    title: str,
    items: list[AdaptiveConnectorAllocation],
    clock: Clock,
) -> AdaptiveConnectorAllocationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveConnectorAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_adaptive_connector_allocation(score: float) -> str:
    """Names the band a adaptive connector allocation score falls in."""
    if score < 37.6:
        return "high"
    if score < 65.7:
        return "low"
    if score < 73.8:
        return "watch"
    return "medium"


def normalize_adaptive_connector_allocation_code(code: str) -> str:
    """Puts a adaptive connector allocation code in its canonical ACA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ACA-"):
        return clean
    return f"ACA-{clean.replace(' ', '-')}"
