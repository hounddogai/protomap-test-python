"""Rolling check run proposals: the record, its stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class RollingCheckRunProposalStatus(StrEnum):
    """Where a rolling check run proposal is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollingCheckRunProposal:
    """A rolling check run proposal as the check run team keeps it."""

    code: str
    name: str
    threshold: float
    budget: float
    owner_team: str
    ends_at: int
    status: RollingCheckRunProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingCheckRunProposalStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollingCheckRunProposalStatus) -> bool:
        match self.status:
            case RollingCheckRunProposalStatus.PROPOSED:
                return next_ == RollingCheckRunProposalStatus.REJECTED
            case RollingCheckRunProposalStatus.APPROVED:
                return next_ == RollingCheckRunProposalStatus.REJECTED
            case RollingCheckRunProposalStatus.REJECTED:
                match next_:
                    case RollingCheckRunProposalStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RollingCheckRunProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling check run proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_volume(self) -> float:
        return round(self.budget + float(self.ends_at), 2)

    def copy(self) -> RollingCheckRunProposal:
        return RollingCheckRunProposal(
            code=self.code,
            name=self.name,
            threshold=self.threshold,
            budget=self.budget,
            owner_team=self.owner_team,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_rolling_check_run_proposal(code: str, name: str) -> RollingCheckRunProposal:
    """Starts a rolling check run proposal in status proposed."""
    return RollingCheckRunProposal(
        code=code,
        name=name,
        threshold=0.0,
        budget=0.0,
        owner_team="",
        ends_at=0,
        status=RollingCheckRunProposalStatus.PROPOSED,
    )


class RollingCheckRunProposalStore(Protocol):
    """Keeps rolling check run proposals by code."""

    def find(self, code: str) -> RollingCheckRunProposal | None: ...

    def save(self, item: RollingCheckRunProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingCheckRunProposal]: ...


@dataclass
class MemoryRollingCheckRunProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingCheckRunProposal]
    order: list[str]

    def find(self, code: str) -> RollingCheckRunProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingCheckRunProposal) -> None:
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

    def list(self) -> list[RollingCheckRunProposal]:
        out: list[RollingCheckRunProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_check_run_proposal_store() -> RollingCheckRunProposalStore:
    return MemoryRollingCheckRunProposalStore(items={}, order=[])


@dataclass
class CachedRollingCheckRunProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingCheckRunProposalStore
    entries: dict[str, RollingCheckRunProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingCheckRunProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingCheckRunProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingCheckRunProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingCheckRunProposal]:
        return self.inner.list()


def new_cached_rolling_check_run_proposal_store(
    inner: MemoryRollingCheckRunProposalStore,
    ttl: int,
    clock: Clock,
) -> RollingCheckRunProposalStore:
    return CachedRollingCheckRunProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingCheckRunProposalQuery:
    """Selects rolling check run proposals. Empty fields match all."""

    owner_team: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingCheckRunProposal) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingCheckRunProposal]) -> list[RollingCheckRunProposal]:
        matched: list[RollingCheckRunProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_check_run_proposals(
    store: RollingCheckRunProposalStore,
    query: RollingCheckRunProposalQuery,
) -> list[RollingCheckRunProposal]:
    return query.apply(store.list())


class RollingCheckRunProposalStep(Protocol):
    """One step of the rolling check run proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingCheckRunProposal, value: float) -> float: ...


@dataclass
class MinimumRollingCheckRunProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingCheckRunProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedRollingCheckRunProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingCheckRunProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRollingCheckRunProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingCheckRunProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RollingCheckRunProposalEngine:
    """Runs the rolling check run proposal steps in order and keeps a trace of each."""

    steps: list[RollingCheckRunProposalStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingCheckRunProposal) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingCheckRunProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_check_run_proposal_engine(flags: Registry) -> RollingCheckRunProposalEngine:
    return RollingCheckRunProposalEngine(
        steps=[MinimumRollingCheckRunProposalAdjuster(minimum=12.2), FlaggedRollingCheckRunProposalAdjuster(flags=flags, flag="rolling-check-run-proposal-default", percent=-1.1), CapRollingCheckRunProposalAdjuster(cap=13191.0)],
        trace=[],
        floor=1.1,
        ceiling=16276.5,
    )


def classify_rolling_check_run_proposal(score: float) -> str:
    """Names the band a rolling check run proposal score falls in."""
    if score < 80.7:
        return "high"
    if score < 81.8:
        return "watch"
    return "ok"


def rolling_check_run_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
