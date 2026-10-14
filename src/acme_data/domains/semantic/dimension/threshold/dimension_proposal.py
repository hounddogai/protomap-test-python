"""Dimension proposals: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DimensionProposalStatus(StrEnum):
    """Where a dimension proposal is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DimensionProposal:
    """One dimension proposal, with what the planners need to act on it."""

    code: str
    name: str
    title: str
    drift: float
    cost: float
    limit: int
    status: DimensionProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionProposalStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DimensionProposalStatus) -> bool:
        match self.status:
            case DimensionProposalStatus.DRAFT:
                return next_ == DimensionProposalStatus.ACTIVE or next_ == DimensionProposalStatus.SUSPENDED
            case DimensionProposalStatus.PENDING:
                return next_ == DimensionProposalStatus.ACTIVE or next_ == DimensionProposalStatus.SUSPENDED
            case DimensionProposalStatus.ACTIVE:
                match next_:
                    case DimensionProposalStatus.SUSPENDED:
                        return True
                return False
            case DimensionProposalStatus.SUSPENDED:
                return next_ == DimensionProposalStatus.CLOSED
        return False

    def move_to(self, next_: DimensionProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_volume(self) -> float:
        return round(self.cost - float(self.limit), 2)

    def copy(self) -> DimensionProposal:
        return DimensionProposal(
            code=self.code,
            name=self.name,
            title=self.title,
            drift=self.drift,
            cost=self.cost,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_dimension_proposal(code: str, name: str) -> DimensionProposal:
    """Starts a dimension proposal in status draft."""
    return DimensionProposal(
        code=code,
        name=name,
        title="",
        drift=0.0,
        cost=0.0,
        limit=0,
        status=DimensionProposalStatus.DRAFT,
    )


class DimensionProposalStore(Protocol):
    """Keeps dimension proposals by code."""

    def find(self, code: str) -> DimensionProposal | None: ...

    def save(self, item: DimensionProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DimensionProposal]: ...


@dataclass
class MemoryDimensionProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DimensionProposal]
    order: list[str]

    def find(self, code: str) -> DimensionProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DimensionProposal) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[DimensionProposal]:
        out: list[DimensionProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dimension_proposal_store() -> DimensionProposalStore:
    return MemoryDimensionProposalStore(items={}, order=[])


@dataclass
class CachedDimensionProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDimensionProposalStore
    entries: dict[str, DimensionProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DimensionProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DimensionProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DimensionProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DimensionProposal]:
        return self.inner.list()


def new_cached_dimension_proposal_store(
    inner: MemoryDimensionProposalStore,
    ttl: int,
    clock: Clock,
) -> DimensionProposalStore:
    return CachedDimensionProposalStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DimensionProposalQuery:
    """Selects dimension proposals. Empty fields match all."""

    name: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: DimensionProposal) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DimensionProposal]) -> list[DimensionProposal]:
        matched: list[DimensionProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dimension_proposals(
    store: DimensionProposalStore,
    query: DimensionProposalQuery,
) -> list[DimensionProposal]:
    return query.apply(store.list())


class DimensionProposalFactor(Protocol):
    """One step of the dimension proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DimensionProposal, value: float) -> float: ...


@dataclass
class PercentDimensionProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DimensionProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDimensionProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DimensionProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedDimensionProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DimensionProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DimensionProposalEngine:
    """Runs the dimension proposal steps in order and keeps a trace of each."""

    steps: list[DimensionProposalFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DimensionProposal) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DimensionProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_dimension_proposal_engine(flags: Registry) -> DimensionProposalEngine:
    return DimensionProposalEngine(
        steps=[PercentDimensionProposalAdjuster(percent=-23.6), TieredDimensionProposalAdjuster(bounds=[863.0, 2300.0, 2545.0], rates=[1.07, 0.84, 0.86]), FlaggedDimensionProposalAdjuster(flags=flags, flag="dimension-proposal-global", percent=-9.2)],
        trace=[],
        floor=1.2,
        ceiling=29587.1,
    )


@dataclass
class DimensionProposalReport:
    """Totals of dimension proposals by name."""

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


def build_dimension_proposal_report(
    title: str,
    items: list[DimensionProposal],
    clock: Clock,
) -> DimensionProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return DimensionProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_dimension_proposal_code(code: str) -> str:
    """Puts a dimension proposal code in its canonical DP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DP-"):
        return clean
    return f"DP-{clean.replace(' ', '-')}"


def classify_dimension_proposal(score: float) -> str:
    """Names the band a dimension proposal score falls in."""
    if score < 61.7:
        return "watch"
    if score < 85.7:
        return "medium"
    return "low"
