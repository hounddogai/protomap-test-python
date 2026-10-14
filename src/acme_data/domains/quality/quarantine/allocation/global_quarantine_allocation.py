"""Global quarantine allocations: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalQuarantineAllocationStatus(StrEnum):
    """Where a global quarantine allocation is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlobalQuarantineAllocation:
    """A global quarantine allocation. Its code is unique within a tenant."""

    code: str
    label: str
    summary: str
    attempts: int
    checksum: str
    owner_id: str
    timezone: str
    priority: int
    approved: bool
    status: GlobalQuarantineAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalQuarantineAllocationStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalQuarantineAllocationStatus) -> bool:
        match self.status:
            case GlobalQuarantineAllocationStatus.REQUESTED:
                return next_ == GlobalQuarantineAllocationStatus.EXPIRED
            case GlobalQuarantineAllocationStatus.GRANTED:
                return next_ == GlobalQuarantineAllocationStatus.REVOKED or next_ == GlobalQuarantineAllocationStatus.EXPIRED
            case GlobalQuarantineAllocationStatus.REVOKED:
                return next_ == GlobalQuarantineAllocationStatus.EXPIRED
        return False

    def move_to(self, next_: GlobalQuarantineAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global quarantine allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_total(self) -> float:
        return round(float(self.attempts) * float(self.priority), 2)

    def copy(self) -> GlobalQuarantineAllocation:
        return GlobalQuarantineAllocation(
            code=self.code,
            label=self.label,
            summary=self.summary,
            attempts=self.attempts,
            checksum=self.checksum,
            owner_id=self.owner_id,
            timezone=self.timezone,
            priority=self.priority,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_quarantine_allocation(code: str, label: str) -> GlobalQuarantineAllocation:
    """Starts a global quarantine allocation in status requested."""
    return GlobalQuarantineAllocation(
        code=code,
        label=label,
        summary="",
        attempts=0,
        checksum="",
        owner_id="",
        timezone="",
        priority=0,
        approved=False,
        status=GlobalQuarantineAllocationStatus.REQUESTED,
    )


class GlobalQuarantineAllocationRule(Protocol):
    """A rule a global quarantine allocation must pass. Check returns its problems, or none."""

    def check(self, item: GlobalQuarantineAllocation) -> list[str]: ...


@dataclass
class GlobalQuarantineAllocationRequiredSummaryRule:
    message: str

    def check(self, item: GlobalQuarantineAllocation) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalQuarantineAllocationChecksumLengthRule:
    max_length: int

    def check(self, item: GlobalQuarantineAllocation) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalQuarantineAllocationSummaryLengthRule:
    max_length: int

    def check(self, item: GlobalQuarantineAllocation) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalQuarantineAllocationValidator:
    """Runs every rule of a global quarantine allocation."""

    rules: list[GlobalQuarantineAllocationRule]

    def validate(self, item: GlobalQuarantineAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalQuarantineAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalQuarantineAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_quarantine_allocation_validator() -> GlobalQuarantineAllocationValidator:
    return GlobalQuarantineAllocationValidator(
        rules=[GlobalQuarantineAllocationRequiredSummaryRule(message="global quarantine allocation needs an entry"), GlobalQuarantineAllocationChecksumLengthRule(max_length=16), GlobalQuarantineAllocationSummaryLengthRule(max_length=80)],
    )


class GlobalQuarantineAllocationAdjuster(Protocol):
    """One step of the global quarantine allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalQuarantineAllocation, value: float) -> float: ...


@dataclass
class CapGlobalQuarantineAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalQuarantineAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class GlobalQuarantineAllocationAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: GlobalQuarantineAllocation, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class MinimumGlobalQuarantineAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalQuarantineAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedGlobalQuarantineAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalQuarantineAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalQuarantineAllocationEngine:
    """Runs the global quarantine allocation steps in order and keeps a trace of each."""

    steps: list[GlobalQuarantineAllocationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalQuarantineAllocation) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalQuarantineAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_quarantine_allocation_engine(flags: Registry) -> GlobalQuarantineAllocationEngine:
    return GlobalQuarantineAllocationEngine(
        steps=[CapGlobalQuarantineAllocationAdjuster(cap=5882.0), GlobalQuarantineAllocationAttemptsOffsetAdjuster(weight=1.66), MinimumGlobalQuarantineAllocationAdjuster(minimum=40.6), FlaggedGlobalQuarantineAllocationAdjuster(flags=flags, flag="global-quarantine-allocation-default", percent=9.4)],
        trace=[],
        floor=1.3,
        ceiling=27224.9,
    )


@dataclass
class GlobalQuarantineAllocationReport:
    """Totals of global quarantine allocations by label."""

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


def build_global_quarantine_allocation_report(
    title: str,
    items: list[GlobalQuarantineAllocation],
    clock: Clock,
) -> GlobalQuarantineAllocationReport:
    groups: dict[str, list[GlobalQuarantineAllocation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalQuarantineAllocation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return GlobalQuarantineAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_quarantine_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def classify_global_quarantine_allocation(score: float) -> str:
    """Names the band a global quarantine allocation score falls in."""
    if score < 47.5:
        return "critical"
    if score < 90.4:
        return "minimal"
    return "high"
