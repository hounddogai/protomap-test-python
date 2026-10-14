"""Storage tier proposals: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StorageTierProposalStatus(StrEnum):
    """Where a storage tier proposal is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StorageTierProposal:
    """A storage tier proposal as the storage tier team keeps it."""

    code: str
    title: str
    version: int
    source: str
    weight: float
    locale: str
    row_count: int
    label: str
    retries: int
    status: StorageTierProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierProposalStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StorageTierProposalStatus) -> bool:
        match self.status:
            case StorageTierProposalStatus.CREATED:
                match next_:
                    case StorageTierProposalStatus.VALIDATED | StorageTierProposalStatus.PUBLISHED:
                        return True
                return False
            case StorageTierProposalStatus.VALIDATED:
                match next_:
                    case StorageTierProposalStatus.PUBLISHED | StorageTierProposalStatus.RETIRED:
                        return True
                return False
            case StorageTierProposalStatus.PUBLISHED:
                return next_ == StorageTierProposalStatus.RETIRED
        return False

    def move_to(self, next_: StorageTierProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_exposure(self) -> float:
        return round(float(self.row_count) - float(self.version), 2)

    def copy(self) -> StorageTierProposal:
        return StorageTierProposal(
            code=self.code,
            title=self.title,
            version=self.version,
            source=self.source,
            weight=self.weight,
            locale=self.locale,
            row_count=self.row_count,
            label=self.label,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_storage_tier_proposal(code: str, title: str) -> StorageTierProposal:
    """Starts a storage tier proposal in status created."""
    return StorageTierProposal(
        code=code,
        title=title,
        version=0,
        source="",
        weight=0.0,
        locale="",
        row_count=0,
        label="",
        retries=0,
        status=StorageTierProposalStatus.CREATED,
    )


class StorageTierProposalStore(Protocol):
    """Keeps storage tier proposals by code."""

    def find(self, code: str) -> StorageTierProposal | None: ...

    def save(self, item: StorageTierProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StorageTierProposal]: ...


@dataclass
class MemoryStorageTierProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StorageTierProposal]
    order: list[str]

    def find(self, code: str) -> StorageTierProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StorageTierProposal) -> None:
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

    def list(self) -> list[StorageTierProposal]:
        out: list[StorageTierProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_storage_tier_proposal_store() -> StorageTierProposalStore:
    return MemoryStorageTierProposalStore(items={}, order=[])


@dataclass
class CachedStorageTierProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStorageTierProposalStore
    entries: dict[str, StorageTierProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StorageTierProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StorageTierProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StorageTierProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StorageTierProposal]:
        return self.inner.list()


def new_cached_storage_tier_proposal_store(
    inner: MemoryStorageTierProposalStore,
    ttl: int,
    clock: Clock,
) -> StorageTierProposalStore:
    return CachedStorageTierProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StorageTierProposalQuery:
    """Selects storage tier proposals. Empty fields match all."""

    source: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: StorageTierProposal) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StorageTierProposal]) -> list[StorageTierProposal]:
        matched: list[StorageTierProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_storage_tier_proposals(
    store: StorageTierProposalStore,
    query: StorageTierProposalQuery,
) -> list[StorageTierProposal]:
    return query.apply(store.list())


class StorageTierProposalFactor(Protocol):
    """One step of the storage tier proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StorageTierProposal, value: float) -> float: ...


@dataclass
class StorageTierProposalRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: StorageTierProposal, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class FlaggedStorageTierProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StorageTierProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourceStorageTierProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: StorageTierProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentStorageTierProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StorageTierProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StorageTierProposalEngine:
    """Runs the storage tier proposal steps in order and keeps a trace of each."""

    steps: list[StorageTierProposalFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StorageTierProposal) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[StorageTierProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_storage_tier_proposal_engine(flags: Registry) -> StorageTierProposalEngine:
    return StorageTierProposalEngine(
        steps=[StorageTierProposalRetriesOffsetAdjuster(weight=0.52), FlaggedStorageTierProposalAdjuster(flags=flags, flag="storage-tier-proposal-scheduled", percent=6.1), SourceStorageTierProposalAdjuster(factors={"east": 0.92}), PercentStorageTierProposalAdjuster(percent=-18.7)],
        trace=[],
        floor=4.8,
        ceiling=87661.7,
    )


@dataclass
class StorageTierProposalReport:
    """Totals of storage tier proposals by source."""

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


def build_storage_tier_proposal_report(
    title: str,
    items: list[StorageTierProposal],
    clock: Clock,
) -> StorageTierProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return StorageTierProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def storage_tier_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 68955.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 68955.0:
            break
        spent += amount
        accepted += 1
    return accepted


def storage_tier_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400
