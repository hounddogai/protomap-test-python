"""Adaptive notebook proposals: the record, its stores, calculation, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.entry.seasonal_export_window import SeasonalExportWindow
from acme_data.domains.notebooks.export_item.entry.weighted_export_entry import normalize_weighted_export_entry_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class AdaptiveNotebookProposalStatus(StrEnum):
    """Where a adaptive notebook proposal is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AdaptiveNotebookProposal:
    """A adaptive notebook proposal as the notebook team keeps it."""

    code: str
    title: str
    notes: str
    owner_team: str
    dataset_id: str
    window_days: int
    approved: bool
    budget: float
    channel: str
    null_ratio: float
    status: AdaptiveNotebookProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveNotebookProposalStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveNotebookProposalStatus) -> bool:
        match self.status:
            case AdaptiveNotebookProposalStatus.CREATED:
                match next_:
                    case AdaptiveNotebookProposalStatus.PUBLISHED | AdaptiveNotebookProposalStatus.RETIRED:
                        return True
                return False
            case AdaptiveNotebookProposalStatus.VALIDATED:
                return next_ == AdaptiveNotebookProposalStatus.PUBLISHED
            case AdaptiveNotebookProposalStatus.PUBLISHED:
                match next_:
                    case AdaptiveNotebookProposalStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveNotebookProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive notebook proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_exposure(self) -> float:
        return round(float(self.window_days) * self.budget, 2)

    def copy(self) -> AdaptiveNotebookProposal:
        return AdaptiveNotebookProposal(
            code=self.code,
            title=self.title,
            notes=self.notes,
            owner_team=self.owner_team,
            dataset_id=self.dataset_id,
            window_days=self.window_days,
            approved=self.approved,
            budget=self.budget,
            channel=self.channel,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_adaptive_notebook_proposal(code: str, title: str) -> AdaptiveNotebookProposal:
    """Starts a adaptive notebook proposal in status created."""
    return AdaptiveNotebookProposal(
        code=code,
        title=title,
        notes="",
        owner_team="",
        dataset_id="",
        window_days=0,
        approved=False,
        budget=0.0,
        channel="",
        null_ratio=0.0,
        status=AdaptiveNotebookProposalStatus.CREATED,
    )


class AdaptiveNotebookProposalStore(Protocol):
    """Keeps adaptive notebook proposals by code."""

    def find(self, code: str) -> AdaptiveNotebookProposal | None: ...

    def save(self, item: AdaptiveNotebookProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveNotebookProposal]: ...


@dataclass
class MemoryAdaptiveNotebookProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveNotebookProposal]
    order: list[str]

    def find(self, code: str) -> AdaptiveNotebookProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveNotebookProposal) -> None:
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

    def list(self) -> list[AdaptiveNotebookProposal]:
        out: list[AdaptiveNotebookProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_notebook_proposal_store() -> AdaptiveNotebookProposalStore:
    return MemoryAdaptiveNotebookProposalStore(items={}, order=[])


@dataclass
class CachedAdaptiveNotebookProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveNotebookProposalStore
    entries: dict[str, AdaptiveNotebookProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveNotebookProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveNotebookProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveNotebookProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveNotebookProposal]:
        return self.inner.list()


def new_cached_adaptive_notebook_proposal_store(
    inner: MemoryAdaptiveNotebookProposalStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveNotebookProposalStore:
    return CachedAdaptiveNotebookProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveNotebookProposalQuery:
    """Selects adaptive notebook proposals. Empty fields match all."""

    owner_team: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveNotebookProposal) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveNotebookProposal]) -> list[AdaptiveNotebookProposal]:
        matched: list[AdaptiveNotebookProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_notebook_proposals(
    store: AdaptiveNotebookProposalStore,
    query: AdaptiveNotebookProposalQuery,
) -> list[AdaptiveNotebookProposal]:
    return query.apply(store.list())


class AdaptiveNotebookProposalAdjuster(Protocol):
    """One step of the adaptive notebook proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveNotebookProposal, value: float) -> float: ...


@dataclass
class OwnerTeamAdaptiveNotebookProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: AdaptiveNotebookProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapAdaptiveNotebookProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveNotebookProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentAdaptiveNotebookProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveNotebookProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredAdaptiveNotebookProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveNotebookProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedAdaptiveNotebookProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveNotebookProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveNotebookProposalEngine:
    """Runs the adaptive notebook proposal steps in order and keeps a trace of each."""

    steps: list[AdaptiveNotebookProposalAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveNotebookProposal) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[AdaptiveNotebookProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_notebook_proposal_engine(flags: Registry) -> AdaptiveNotebookProposalEngine:
    return AdaptiveNotebookProposalEngine(
        steps=[OwnerTeamAdaptiveNotebookProposalAdjuster(factors={"south": 0.72, "central": 0.78}), CapAdaptiveNotebookProposalAdjuster(cap=22112.0), PercentAdaptiveNotebookProposalAdjuster(percent=-2.6), TieredAdaptiveNotebookProposalAdjuster(bounds=[534.0, 914.0, 4385.0, 4410.0], rates=[0.85, 0.97, 1.15, 1.17]), FlaggedAdaptiveNotebookProposalAdjuster(flags=flags, flag="adaptive-notebook-proposal-weighted", percent=0.3)],
        trace=[],
        floor=0.7,
        ceiling=7312.1,
    )


def adaptive_notebook_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.56
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def adaptive_notebook_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def adaptive_notebook_proposal_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_adaptive_notebook_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-notebook-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_seasonal_export_windows_for_proposal(items: list[SeasonalExportWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_adaptive_notebook_proposals_from_window(
    items: list[SeasonalExportWindow],
) -> list[AdaptiveNotebookProposal]:
    out: list[AdaptiveNotebookProposal] = []
    for item in items:
        derived = new_adaptive_notebook_proposal(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def settle_adaptive_notebook_proposal(item: AdaptiveNotebookProposal) -> str:
    return normalize_weighted_export_entry_code(item.code)
