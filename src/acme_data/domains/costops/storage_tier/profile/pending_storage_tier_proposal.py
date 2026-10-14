"""Pending storage tier proposals: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class PendingStorageTierProposalStatus(StrEnum):
    """Where a pending storage tier proposal is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PendingStorageTierProposal:
    """A pending storage tier proposal as the storage tier team keeps it."""

    code: str
    name: str
    drift: float
    segment: str
    tags: list[str]
    version: int
    notes: str
    floor_value: float
    status: PendingStorageTierProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingStorageTierProposalStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PendingStorageTierProposalStatus) -> bool:
        match self.status:
            case PendingStorageTierProposalStatus.CREATED:
                return next_ == PendingStorageTierProposalStatus.PUBLISHED or next_ == PendingStorageTierProposalStatus.RETIRED
            case PendingStorageTierProposalStatus.VALIDATED:
                return next_ == PendingStorageTierProposalStatus.PUBLISHED or next_ == PendingStorageTierProposalStatus.RETIRED
            case PendingStorageTierProposalStatus.PUBLISHED:
                return next_ == PendingStorageTierProposalStatus.RETIRED
        return False

    def move_to(self, next_: PendingStorageTierProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending storage tier proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'pending storage tier proposal'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_total(self) -> float:
        return round(self.drift - float(self.version), 2)

    def copy(self) -> PendingStorageTierProposal:
        return PendingStorageTierProposal(
            code=self.code,
            name=self.name,
            drift=self.drift,
            segment=self.segment,
            tags=self.tags,
            version=self.version,
            notes=self.notes,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_pending_storage_tier_proposal(code: str, name: str) -> PendingStorageTierProposal:
    """Starts a pending storage tier proposal in status created."""
    return PendingStorageTierProposal(
        code=code,
        name=name,
        drift=0.0,
        segment="",
        tags=[],
        version=0,
        notes="",
        floor_value=0.0,
        status=PendingStorageTierProposalStatus.CREATED,
    )


class PendingStorageTierProposalStore(Protocol):
    """Keeps pending storage tier proposals by code."""

    def find(self, code: str) -> PendingStorageTierProposal | None: ...

    def save(self, item: PendingStorageTierProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingStorageTierProposal]: ...


@dataclass
class MemoryPendingStorageTierProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingStorageTierProposal]
    order: list[str]

    def find(self, code: str) -> PendingStorageTierProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingStorageTierProposal) -> None:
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

    def list(self) -> list[PendingStorageTierProposal]:
        out: list[PendingStorageTierProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_storage_tier_proposal_store() -> PendingStorageTierProposalStore:
    return MemoryPendingStorageTierProposalStore(items={}, order=[])


@dataclass
class CachedPendingStorageTierProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingStorageTierProposalStore
    entries: dict[str, PendingStorageTierProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingStorageTierProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingStorageTierProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingStorageTierProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingStorageTierProposal]:
        return self.inner.list()


def new_cached_pending_storage_tier_proposal_store(
    inner: MemoryPendingStorageTierProposalStore,
    ttl: int,
    clock: Clock,
) -> PendingStorageTierProposalStore:
    return CachedPendingStorageTierProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingStorageTierProposalQuery:
    """Selects pending storage tier proposals. Empty fields match all."""

    segment: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingStorageTierProposal) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingStorageTierProposal]) -> list[PendingStorageTierProposal]:
        matched: list[PendingStorageTierProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_storage_tier_proposals(
    store: PendingStorageTierProposalStore,
    query: PendingStorageTierProposalQuery,
) -> list[PendingStorageTierProposal]:
    return query.apply(store.list())


class PendingStorageTierProposalAdjuster(Protocol):
    """One step of the pending storage tier proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingStorageTierProposal, value: float) -> float: ...


@dataclass
class TieredPendingStorageTierProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingStorageTierProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SegmentPendingStorageTierProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: PendingStorageTierProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedPendingStorageTierProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingStorageTierProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPendingStorageTierProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingStorageTierProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PendingStorageTierProposalEngine:
    """Runs the pending storage tier proposal steps in order and keeps a trace of each."""

    steps: list[PendingStorageTierProposalAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingStorageTierProposal) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[PendingStorageTierProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_storage_tier_proposal_engine(flags: Registry) -> PendingStorageTierProposalEngine:
    return PendingStorageTierProposalEngine(
        steps=[TieredPendingStorageTierProposalAdjuster(bounds=[781.0, 5388.0, 8131.0, 8189.0], rates=[1.16, 0.87, 0.96, 1.1]), SegmentPendingStorageTierProposalAdjuster(factors={"retail": 0.92}), FlaggedPendingStorageTierProposalAdjuster(flags=flags, flag="pending-storage-tier-proposal-primary", percent=7.2), RoundingPendingStorageTierProposalAdjuster(step=1.0)],
        trace=[],
        floor=2.6,
        ceiling=88432.8,
    )


@dataclass
class PendingStorageTierProposalView:
    """How screens and exports show a pending storage tier proposal."""

    code: str
    name: str
    drift_text: str
    segment: str
    version: str
    notes: str
    floor_value: str
    status_label: str


def to_pending_storage_tier_proposal_view(item: PendingStorageTierProposal) -> PendingStorageTierProposalView:
    return PendingStorageTierProposalView(
        code=item.code,
        name=truncate(item.name, 64),
        drift_text=format(item.drift, ".2f"),
        segment=item.segment,
        version=str(item.version),
        notes=item.notes,
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_storage_tier_proposal_views(
    items: list[PendingStorageTierProposal],
) -> list[PendingStorageTierProposalView]:
    views: list[PendingStorageTierProposalView] = []
    for item in items:
        views.append(to_pending_storage_tier_proposal_view(item))
    return views


def sum_pending_storage_tier_proposal_view(view: PendingStorageTierProposalView) -> float:
    parsed_drift = float(view.drift_text)
    parsed_version = int(view.version)
    parsed_floor_value = float(view.floor_value)
    return parsed_drift + float(parsed_version) + parsed_floor_value


def pending_storage_tier_proposal_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def pending_storage_tier_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.12
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_pending_storage_tier_proposal_code(code: str) -> str:
    """Puts a pending storage tier proposal code in its canonical PSTP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PSTP-"):
        return clean
    return f"PSTP-{clean.replace(' ', '-')}"
