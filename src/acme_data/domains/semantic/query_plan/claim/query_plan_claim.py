"""Query plan claims: the record, its calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class QueryPlanClaimStatus(StrEnum):
    """Where a query plan claim is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class QueryPlanClaim:
    """The record of a query plan claim and its current status."""

    code: str
    title: str
    window_days: int
    ratio: float
    source: str
    minimum: float
    starts_at: int
    job_id: str
    attributes: dict[str, str]
    capacity: int
    status: QueryPlanClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanClaimStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanClaimStatus) -> bool:
        match self.status:
            case QueryPlanClaimStatus.PLANNED:
                return next_ == QueryPlanClaimStatus.IN_PROGRESS
            case QueryPlanClaimStatus.SCHEDULED:
                match next_:
                    case QueryPlanClaimStatus.CANCELLED:
                        return True
                return False
            case QueryPlanClaimStatus.IN_PROGRESS:
                return next_ == QueryPlanClaimStatus.COMPLETED or next_ == QueryPlanClaimStatus.CANCELLED
            case QueryPlanClaimStatus.COMPLETED:
                return next_ == QueryPlanClaimStatus.CANCELLED
        return False

    def move_to(self, next_: QueryPlanClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_exposure(self) -> float:
        return round(self.ratio - float(self.starts_at), 2)

    def copy(self) -> QueryPlanClaim:
        return QueryPlanClaim(
            code=self.code,
            title=self.title,
            window_days=self.window_days,
            ratio=self.ratio,
            source=self.source,
            minimum=self.minimum,
            starts_at=self.starts_at,
            job_id=self.job_id,
            attributes=self.attributes,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_query_plan_claim(code: str, title: str) -> QueryPlanClaim:
    """Starts a query plan claim in status planned."""
    return QueryPlanClaim(
        code=code,
        title=title,
        window_days=0,
        ratio=0.0,
        source="",
        minimum=0.0,
        starts_at=0,
        job_id="",
        attributes={},
        capacity=0,
        status=QueryPlanClaimStatus.PLANNED,
    )


class QueryPlanClaimFactor(Protocol):
    """One step of the query plan claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryPlanClaim, value: float) -> float: ...


@dataclass
class MinimumQueryPlanClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QueryPlanClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class QueryPlanClaimCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: QueryPlanClaim, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class CapQueryPlanClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QueryPlanClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentQueryPlanClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryPlanClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedQueryPlanClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QueryPlanClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredQueryPlanClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QueryPlanClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class QueryPlanClaimEngine:
    """Runs the query plan claim steps in order and keeps a trace of each."""

    steps: list[QueryPlanClaimFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: QueryPlanClaim) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QueryPlanClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_query_plan_claim_engine(flags: Registry) -> QueryPlanClaimEngine:
    return QueryPlanClaimEngine(
        steps=[MinimumQueryPlanClaimAdjuster(minimum=3.6), QueryPlanClaimCapacityOffsetAdjuster(weight=1.37), CapQueryPlanClaimAdjuster(cap=4733.0), PercentQueryPlanClaimAdjuster(percent=-1.0), FlaggedQueryPlanClaimAdjuster(flags=flags, flag="query-plan-claim-global", percent=-8.3), TieredQueryPlanClaimAdjuster(bounds=[214.0, 2396.0, 2769.0, 5512.0], rates=[1.14, 1.18, 1.0, 0.85])],
        trace=[],
        floor=0.4,
        ceiling=3687.5,
    )


@dataclass
class QueryPlanClaimReport:
    """Totals of query plan claims by source."""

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


def build_query_plan_claim_report(title: str, items: list[QueryPlanClaim], clock: Clock) -> QueryPlanClaimReport:
    groups: dict[str, list[QueryPlanClaim]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[QueryPlanClaim] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return QueryPlanClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_query_plan_claim_code(code: str) -> str:
    """Puts a query plan claim code in its canonical QPC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QPC-"):
        return clean
    return f"QPC-{clean.replace(' ', '-')}"


def query_plan_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16126.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16126.0:
            break
        spent += amount
        accepted += 1
    return accepted
