"""Tiered check run proposals: the record, its stores, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.cycle.adaptive_quarantine_slot import (
    normalize_adaptive_quarantine_slot_code,
)
from acme_data.domains.quality.quarantine.cycle.manual_quarantine_policy import ManualQuarantinePolicy
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredCheckRunProposalStatus(StrEnum):
    """Where a tiered check run proposal is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TieredCheckRunProposal:
    """A tiered check run proposal as the check run team keeps it."""

    code: str
    title: str
    approved: bool
    expires_at: int
    bytes_scanned: int
    description: str
    job_id: str
    phone: str
    status: TieredCheckRunProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredCheckRunProposalStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TieredCheckRunProposalStatus) -> bool:
        match self.status:
            case TieredCheckRunProposalStatus.DRAFT:
                match next_:
                    case TieredCheckRunProposalStatus.ACTIVE:
                        return True
                return False
            case TieredCheckRunProposalStatus.PENDING:
                return next_ == TieredCheckRunProposalStatus.ACTIVE or next_ == TieredCheckRunProposalStatus.CLOSED
            case TieredCheckRunProposalStatus.ACTIVE:
                match next_:
                    case TieredCheckRunProposalStatus.SUSPENDED:
                        return True
                return False
            case TieredCheckRunProposalStatus.SUSPENDED:
                match next_:
                    case TieredCheckRunProposalStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredCheckRunProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered check run proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_exposure(self) -> float:
        return round(float(self.expires_at) + float(self.bytes_scanned), 2)

    def copy(self) -> TieredCheckRunProposal:
        return TieredCheckRunProposal(
            code=self.code,
            title=self.title,
            approved=self.approved,
            expires_at=self.expires_at,
            bytes_scanned=self.bytes_scanned,
            description=self.description,
            job_id=self.job_id,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_check_run_proposal(code: str, title: str) -> TieredCheckRunProposal:
    """Starts a tiered check run proposal in status draft."""
    return TieredCheckRunProposal(
        code=code,
        title=title,
        approved=False,
        expires_at=0,
        bytes_scanned=0,
        description="",
        job_id="",
        phone="",
        status=TieredCheckRunProposalStatus.DRAFT,
    )


class TieredCheckRunProposalStore(Protocol):
    """Keeps tiered check run proposals by code."""

    def find(self, code: str) -> TieredCheckRunProposal | None: ...

    def save(self, item: TieredCheckRunProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredCheckRunProposal]: ...


@dataclass
class MemoryTieredCheckRunProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredCheckRunProposal]
    order: list[str]

    def find(self, code: str) -> TieredCheckRunProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredCheckRunProposal) -> None:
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

    def list(self) -> list[TieredCheckRunProposal]:
        out: list[TieredCheckRunProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_check_run_proposal_store() -> TieredCheckRunProposalStore:
    return MemoryTieredCheckRunProposalStore(items={}, order=[])


@dataclass
class CachedTieredCheckRunProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredCheckRunProposalStore
    entries: dict[str, TieredCheckRunProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredCheckRunProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredCheckRunProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredCheckRunProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredCheckRunProposal]:
        return self.inner.list()


def new_cached_tiered_check_run_proposal_store(
    inner: MemoryTieredCheckRunProposalStore,
    ttl: int,
    clock: Clock,
) -> TieredCheckRunProposalStore:
    return CachedTieredCheckRunProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredCheckRunProposalQuery:
    """Selects tiered check run proposals. Empty fields match all."""

    title: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredCheckRunProposal) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredCheckRunProposal]) -> list[TieredCheckRunProposal]:
        matched: list[TieredCheckRunProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_check_run_proposals(
    store: TieredCheckRunProposalStore,
    query: TieredCheckRunProposalQuery,
) -> list[TieredCheckRunProposal]:
    return query.apply(store.list())


class TieredCheckRunProposalFactor(Protocol):
    """One step of the tiered check run proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredCheckRunProposal, value: float) -> float: ...


@dataclass
class RoundingTieredCheckRunProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredCheckRunProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapTieredCheckRunProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredCheckRunProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleTieredCheckRunProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: TieredCheckRunProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentTieredCheckRunProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredCheckRunProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCheckRunProposalEngine:
    """Runs the tiered check run proposal steps in order and keeps a trace of each."""

    steps: list[TieredCheckRunProposalFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredCheckRunProposal) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredCheckRunProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_check_run_proposal_engine() -> TieredCheckRunProposalEngine:
    return TieredCheckRunProposalEngine(
        steps=[RoundingTieredCheckRunProposalAdjuster(step=1.0), CapTieredCheckRunProposalAdjuster(cap=17931.0), TitleTieredCheckRunProposalAdjuster(factors={"west": 1.16}), PercentTieredCheckRunProposalAdjuster(percent=22.4)],
        trace=[],
        floor=4.8,
        ceiling=66243.1,
    )


@dataclass
class TieredCheckRunProposalReport:
    """Totals of tiered check run proposals by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_tiered_check_run_proposal_report(
    title: str,
    items: list[TieredCheckRunProposal],
    clock: Clock,
) -> TieredCheckRunProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return TieredCheckRunProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_tiered_check_run_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-check-run-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def tiered_check_run_proposal_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_manual_quarantine_policies_for_proposal(items: list[ManualQuarantinePolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_tiered_check_run_proposals_from_policy(
    items: list[ManualQuarantinePolicy],
) -> list[TieredCheckRunProposal]:
    out: list[TieredCheckRunProposal] = []
    for item in items:
        derived = new_tiered_check_run_proposal(item.code + "-draft", item.label())
        out.append(derived)
    return out


def apply_tiered_check_run_proposal(item: TieredCheckRunProposal) -> str:
    return normalize_adaptive_quarantine_slot_code(item.code)
