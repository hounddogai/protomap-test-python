"""Pending domain allocations: the record, its calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingDomainAllocationStatus(StrEnum):
    """Where a pending domain allocation is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PendingDomainAllocation:
    """One pending domain allocation, with what the planners need to act on it."""

    code: str
    name: str
    owner_id: str
    sample_rate: float
    capacity: int
    visible: bool
    schema_version: int
    reviewer: str
    status: PendingDomainAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingDomainAllocationStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PendingDomainAllocationStatus) -> bool:
        match self.status:
            case PendingDomainAllocationStatus.REQUESTED:
                return next_ == PendingDomainAllocationStatus.EXPIRED
            case PendingDomainAllocationStatus.GRANTED:
                match next_:
                    case PendingDomainAllocationStatus.REVOKED | PendingDomainAllocationStatus.EXPIRED:
                        return True
                return False
            case PendingDomainAllocationStatus.REVOKED:
                match next_:
                    case PendingDomainAllocationStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingDomainAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending domain allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_total(self) -> float:
        return round(float(self.capacity) - self.sample_rate, 2)

    def copy(self) -> PendingDomainAllocation:
        return PendingDomainAllocation(
            code=self.code,
            name=self.name,
            owner_id=self.owner_id,
            sample_rate=self.sample_rate,
            capacity=self.capacity,
            visible=self.visible,
            schema_version=self.schema_version,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_domain_allocation(code: str, name: str) -> PendingDomainAllocation:
    """Starts a pending domain allocation in status requested."""
    return PendingDomainAllocation(
        code=code,
        name=name,
        owner_id="",
        sample_rate=0.0,
        capacity=0,
        visible=False,
        schema_version=0,
        reviewer="",
        status=PendingDomainAllocationStatus.REQUESTED,
    )


class PendingDomainAllocationFactor(Protocol):
    """One step of the pending domain allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingDomainAllocation, value: float) -> float: ...


@dataclass
class TieredPendingDomainAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingDomainAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapPendingDomainAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingDomainAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingPendingDomainAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingDomainAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PendingDomainAllocationEngine:
    """Runs the pending domain allocation steps in order and keeps a trace of each."""

    steps: list[PendingDomainAllocationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingDomainAllocation) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingDomainAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_domain_allocation_engine() -> PendingDomainAllocationEngine:
    return PendingDomainAllocationEngine(
        steps=[TieredPendingDomainAllocationAdjuster(bounds=[2322.0, 5730.0], rates=[1.01, 1.0]), CapPendingDomainAllocationAdjuster(cap=42325.0), RoundingPendingDomainAllocationAdjuster(step=0.25)],
        trace=[],
        floor=2.9,
        ceiling=54828.5,
    )


@dataclass
class PendingDomainAllocationReport:
    """Totals of pending domain allocations by name."""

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


def build_pending_domain_allocation_report(
    title: str,
    items: list[PendingDomainAllocation],
    clock: Clock,
) -> PendingDomainAllocationReport:
    groups: dict[str, list[PendingDomainAllocation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingDomainAllocation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return PendingDomainAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_pending_domain_allocation_code(code: str) -> str:
    """Puts a pending domain allocation code in its canonical PDA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PDA-"):
        return clean
    return f"PDA-{clean.replace(' ', '-')}"


def pending_domain_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def pending_domain_allocation_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
