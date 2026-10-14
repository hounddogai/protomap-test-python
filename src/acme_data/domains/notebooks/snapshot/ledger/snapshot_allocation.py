"""Snapshot allocations: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SnapshotAllocationStatus(StrEnum):
    """Where a snapshot allocation is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SnapshotAllocation:
    """The record of a snapshot allocation and its current status."""

    code: str
    title: str
    attributes: dict[str, str]
    ends_at: int
    phone: str
    source: str
    status: SnapshotAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotAllocationStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SnapshotAllocationStatus) -> bool:
        match self.status:
            case SnapshotAllocationStatus.REQUESTED:
                match next_:
                    case SnapshotAllocationStatus.GRANTED | SnapshotAllocationStatus.EXPIRED:
                        return True
                return False
            case SnapshotAllocationStatus.GRANTED:
                return next_ == SnapshotAllocationStatus.REVOKED or next_ == SnapshotAllocationStatus.EXPIRED
            case SnapshotAllocationStatus.REVOKED:
                match next_:
                    case SnapshotAllocationStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SnapshotAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.ends_at)

    def copy(self) -> SnapshotAllocation:
        return SnapshotAllocation(
            code=self.code,
            title=self.title,
            attributes=self.attributes,
            ends_at=self.ends_at,
            phone=self.phone,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_snapshot_allocation(code: str, title: str) -> SnapshotAllocation:
    """Starts a snapshot allocation in status requested."""
    return SnapshotAllocation(
        code=code,
        title=title,
        attributes={},
        ends_at=0,
        phone="",
        source="",
        status=SnapshotAllocationStatus.REQUESTED,
    )


class SnapshotAllocationRule(Protocol):
    """A rule a snapshot allocation must pass. Check returns its problems, or none."""

    def check(self, item: SnapshotAllocation) -> list[str]: ...


@dataclass
class SnapshotAllocationCodeLengthRule:
    max_length: int

    def check(self, item: SnapshotAllocation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotAllocationCodePrefixRule:
    prefix: str

    def check(self, item: SnapshotAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SnapshotAllocationRequiredPhoneRule:
    message: str

    def check(self, item: SnapshotAllocation) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class SnapshotAllocationTitleLengthRule:
    max_length: int

    def check(self, item: SnapshotAllocation) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotAllocationValidator:
    """Runs every rule of a snapshot allocation."""

    rules: list[SnapshotAllocationRule]

    def validate(self, item: SnapshotAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SnapshotAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SnapshotAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_snapshot_allocation_validator() -> SnapshotAllocationValidator:
    return SnapshotAllocationValidator(
        rules=[SnapshotAllocationCodeLengthRule(max_length=3600), SnapshotAllocationCodePrefixRule(prefix="ACM"), SnapshotAllocationRequiredPhoneRule(message="snapshot allocation needs a value"), SnapshotAllocationTitleLengthRule(max_length=3600)],
    )


class SnapshotAllocationStep(Protocol):
    """One step of the snapshot allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SnapshotAllocation, value: float) -> float: ...


@dataclass
class MinimumSnapshotAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SnapshotAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingSnapshotAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SnapshotAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredSnapshotAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SnapshotAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentSnapshotAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SnapshotAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SnapshotAllocationEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: SnapshotAllocation, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class CapSnapshotAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SnapshotAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SnapshotAllocationEngine:
    """Runs the snapshot allocation steps in order and keeps a trace of each."""

    steps: list[SnapshotAllocationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SnapshotAllocation) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SnapshotAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_snapshot_allocation_engine() -> SnapshotAllocationEngine:
    return SnapshotAllocationEngine(
        steps=[MinimumSnapshotAllocationAdjuster(minimum=32.5), RoundingSnapshotAllocationAdjuster(step=0.1), TieredSnapshotAllocationAdjuster(bounds=[1736.0, 3558.0, 4611.0, 6252.0], rates=[1.13, 0.97, 1.19, 0.93]), PercentSnapshotAllocationAdjuster(percent=5.8), SnapshotAllocationEndsAtOffsetAdjuster(weight=1.37), CapSnapshotAllocationAdjuster(cap=29376.0)],
        trace=[],
        floor=3.5,
        ceiling=49020.7,
    )


@dataclass
class SnapshotAllocationView:
    """How screens and exports show a snapshot allocation."""

    code_text: str
    title: str
    ends_at_text: str
    phone: str
    source_text: str
    status_label: str


def to_snapshot_allocation_view(item: SnapshotAllocation) -> SnapshotAllocationView:
    return SnapshotAllocationView(
        code_text=item.code,
        title=item.title,
        ends_at_text=str(item.ends_at),
        phone=item.phone,
        source_text=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_snapshot_allocation_views(items: list[SnapshotAllocation]) -> list[SnapshotAllocationView]:
    views: list[SnapshotAllocationView] = []
    for item in items:
        views.append(to_snapshot_allocation_view(item))
    return views


def sum_snapshot_allocation_view(view: SnapshotAllocationView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    return float(parsed_ends_at)


@dataclass
class SnapshotAllocationReport:
    """Totals of snapshot allocations by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_snapshot_allocation_report(
    title: str,
    items: list[SnapshotAllocation],
    clock: Clock,
) -> SnapshotAllocationReport:
    groups: dict[str, list[SnapshotAllocation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SnapshotAllocation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return SnapshotAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def snapshot_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.72
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_snapshot_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("snapshot-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def snapshot_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
