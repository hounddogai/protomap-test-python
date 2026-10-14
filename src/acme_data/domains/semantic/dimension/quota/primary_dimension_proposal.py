"""Primary dimension proposals: the record, its stores, calculation, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.exception.join_path_notice import JoinPathNotice
from acme_data.domains.semantic.join_path.exception.join_path_segment import normalize_join_path_segment_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class PrimaryDimensionProposalStatus(StrEnum):
    """Where a primary dimension proposal is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PrimaryDimensionProposal:
    """One primary dimension proposal, with what the planners need to act on it."""

    code: str
    title: str
    schema_version: int
    pinned: bool
    description: str
    cost: float
    expires_at: int
    owner_team: str
    segment: str
    status: PrimaryDimensionProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryDimensionProposalStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryDimensionProposalStatus) -> bool:
        match self.status:
            case PrimaryDimensionProposalStatus.CREATED:
                return next_ == PrimaryDimensionProposalStatus.VALIDATED or next_ == PrimaryDimensionProposalStatus.RETIRED
            case PrimaryDimensionProposalStatus.VALIDATED:
                match next_:
                    case PrimaryDimensionProposalStatus.RETIRED:
                        return True
                return False
            case PrimaryDimensionProposalStatus.PUBLISHED:
                match next_:
                    case PrimaryDimensionProposalStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryDimensionProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary dimension proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{'primary dimension proposal'} {self.code}"

    def adjusted_total(self) -> float:
        return round(self.cost + float(self.expires_at), 2)

    def copy(self) -> PrimaryDimensionProposal:
        return PrimaryDimensionProposal(
            code=self.code,
            title=self.title,
            schema_version=self.schema_version,
            pinned=self.pinned,
            description=self.description,
            cost=self.cost,
            expires_at=self.expires_at,
            owner_team=self.owner_team,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_primary_dimension_proposal(code: str, title: str) -> PrimaryDimensionProposal:
    """Starts a primary dimension proposal in status created."""
    return PrimaryDimensionProposal(
        code=code,
        title=title,
        schema_version=0,
        pinned=False,
        description="",
        cost=0.0,
        expires_at=0,
        owner_team="",
        segment="",
        status=PrimaryDimensionProposalStatus.CREATED,
    )


class PrimaryDimensionProposalStore(Protocol):
    """Keeps primary dimension proposals by code."""

    def find(self, code: str) -> PrimaryDimensionProposal | None: ...

    def save(self, item: PrimaryDimensionProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryDimensionProposal]: ...


@dataclass
class MemoryPrimaryDimensionProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryDimensionProposal]
    order: list[str]

    def find(self, code: str) -> PrimaryDimensionProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryDimensionProposal) -> None:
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

    def list(self) -> list[PrimaryDimensionProposal]:
        out: list[PrimaryDimensionProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_dimension_proposal_store() -> PrimaryDimensionProposalStore:
    return MemoryPrimaryDimensionProposalStore(items={}, order=[])


@dataclass
class CachedPrimaryDimensionProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryDimensionProposalStore
    entries: dict[str, PrimaryDimensionProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryDimensionProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryDimensionProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryDimensionProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryDimensionProposal]:
        return self.inner.list()


def new_cached_primary_dimension_proposal_store(
    inner: MemoryPrimaryDimensionProposalStore,
    ttl: int,
    clock: Clock,
) -> PrimaryDimensionProposalStore:
    return CachedPrimaryDimensionProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryDimensionProposalQuery:
    """Selects primary dimension proposals. Empty fields match all."""

    owner_team: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryDimensionProposal) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryDimensionProposal]) -> list[PrimaryDimensionProposal]:
        matched: list[PrimaryDimensionProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_dimension_proposals(
    store: PrimaryDimensionProposalStore,
    query: PrimaryDimensionProposalQuery,
) -> list[PrimaryDimensionProposal]:
    return query.apply(store.list())


class PrimaryDimensionProposalModifier(Protocol):
    """One step of the primary dimension proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryDimensionProposal, value: float) -> float: ...


@dataclass
class PrimaryDimensionProposalExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: PrimaryDimensionProposal, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class PercentPrimaryDimensionProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryDimensionProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPrimaryDimensionProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryDimensionProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryDimensionProposalEngine:
    """Runs the primary dimension proposal steps in order and keeps a trace of each."""

    steps: list[PrimaryDimensionProposalModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PrimaryDimensionProposal) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryDimensionProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_primary_dimension_proposal_engine() -> PrimaryDimensionProposalEngine:
    return PrimaryDimensionProposalEngine(
        steps=[PrimaryDimensionProposalExpiresAtOffsetAdjuster(weight=0.12), PercentPrimaryDimensionProposalAdjuster(percent=7.9), RoundingPrimaryDimensionProposalAdjuster(step=0.5)],
        trace=[],
        floor=3.0,
        ceiling=92574.4,
    )


def primary_dimension_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def classify_primary_dimension_proposal(score: float) -> str:
    """Names the band a primary dimension proposal score falls in."""
    if score < 73.4:
        return "ok"
    if score < 80.0:
        return "low"
    return "medium"


def summarize_join_path_notices_for_proposal(items: list[JoinPathNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_primary_dimension_proposals_from_notice(items: list[JoinPathNotice]) -> list[PrimaryDimensionProposal]:
    out: list[PrimaryDimensionProposal] = []
    for item in items:
        derived = new_primary_dimension_proposal(item.code + "-plan", item.label())
        out.append(derived)
    return out


def estimate_primary_dimension_proposal(item: PrimaryDimensionProposal) -> str:
    return normalize_join_path_segment_code(item.code)
