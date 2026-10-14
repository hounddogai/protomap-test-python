"""Fallback replay proposals: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class FallbackReplayProposalStatus(StrEnum):
    """Where a fallback replay proposal is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FallbackReplayProposal:
    """A fallback replay proposal. Its code is unique within a tenant."""

    code: str
    label: str
    currency: str
    category: str
    margin: float
    ceiling: float
    summary: str
    maximum: float
    floor_value: float
    status: FallbackReplayProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackReplayProposalStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackReplayProposalStatus) -> bool:
        match self.status:
            case FallbackReplayProposalStatus.REQUESTED:
                match next_:
                    case FallbackReplayProposalStatus.GRANTED | FallbackReplayProposalStatus.EXPIRED:
                        return True
                return False
            case FallbackReplayProposalStatus.GRANTED:
                match next_:
                    case FallbackReplayProposalStatus.REVOKED:
                        return True
                return False
            case FallbackReplayProposalStatus.REVOKED:
                return next_ == FallbackReplayProposalStatus.EXPIRED
        return False

    def move_to(self, next_: FallbackReplayProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback replay proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_load(self) -> float:
        return round(self.maximum + self.ceiling, 2)

    def copy(self) -> FallbackReplayProposal:
        return FallbackReplayProposal(
            code=self.code,
            label=self.label,
            currency=self.currency,
            category=self.category,
            margin=self.margin,
            ceiling=self.ceiling,
            summary=self.summary,
            maximum=self.maximum,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_fallback_replay_proposal(code: str, label: str) -> FallbackReplayProposal:
    """Starts a fallback replay proposal in status requested."""
    return FallbackReplayProposal(
        code=code,
        label=label,
        currency="",
        category="",
        margin=0.0,
        ceiling=0.0,
        summary="",
        maximum=0.0,
        floor_value=0.0,
        status=FallbackReplayProposalStatus.REQUESTED,
    )


class FallbackReplayProposalStore(Protocol):
    """Keeps fallback replay proposals by code."""

    def find(self, code: str) -> FallbackReplayProposal | None: ...

    def save(self, item: FallbackReplayProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackReplayProposal]: ...


@dataclass
class MemoryFallbackReplayProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackReplayProposal]
    order: list[str]

    def find(self, code: str) -> FallbackReplayProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackReplayProposal) -> None:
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

    def list(self) -> list[FallbackReplayProposal]:
        out: list[FallbackReplayProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_replay_proposal_store() -> FallbackReplayProposalStore:
    return MemoryFallbackReplayProposalStore(items={}, order=[])


@dataclass
class CachedFallbackReplayProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackReplayProposalStore
    entries: dict[str, FallbackReplayProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackReplayProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackReplayProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackReplayProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackReplayProposal]:
        return self.inner.list()


def new_cached_fallback_replay_proposal_store(
    inner: MemoryFallbackReplayProposalStore,
    ttl: int,
    clock: Clock,
) -> FallbackReplayProposalStore:
    return CachedFallbackReplayProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackReplayProposalQuery:
    """Selects fallback replay proposals. Empty fields match all."""

    category: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackReplayProposal) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackReplayProposal]) -> list[FallbackReplayProposal]:
        matched: list[FallbackReplayProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_replay_proposals(
    store: FallbackReplayProposalStore,
    query: FallbackReplayProposalQuery,
) -> list[FallbackReplayProposal]:
    return query.apply(store.list())


class FallbackReplayProposalModifier(Protocol):
    """One step of the fallback replay proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackReplayProposal, value: float) -> float: ...


@dataclass
class CapFallbackReplayProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackReplayProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentFallbackReplayProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackReplayProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumFallbackReplayProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackReplayProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedFallbackReplayProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackReplayProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackReplayProposalEngine:
    """Runs the fallback replay proposal steps in order and keeps a trace of each."""

    steps: list[FallbackReplayProposalModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: FallbackReplayProposal) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackReplayProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_fallback_replay_proposal_engine(flags: Registry) -> FallbackReplayProposalEngine:
    return FallbackReplayProposalEngine(
        steps=[CapFallbackReplayProposalAdjuster(cap=35087.0), PercentFallbackReplayProposalAdjuster(percent=13.3), MinimumFallbackReplayProposalAdjuster(minimum=43.1), FlaggedFallbackReplayProposalAdjuster(flags=flags, flag="fallback-replay-proposal-scheduled", percent=-8.1)],
        trace=[],
        floor=0.3,
        ceiling=7854.7,
    )


@dataclass
class FallbackReplayProposalView:
    """How screens and exports show a fallback replay proposal."""

    code: str
    label: str
    currency: str
    category: str
    margin: str
    ceiling: str
    summary_text: str
    maximum: str
    floor_value: str
    status_label: str


def to_fallback_replay_proposal_view(item: FallbackReplayProposal) -> FallbackReplayProposalView:
    return FallbackReplayProposalView(
        code=item.code,
        label=item.label,
        currency=truncate(item.currency, 120),
        category=item.category,
        margin=format(item.margin, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        summary_text=item.summary,
        maximum=format(item.maximum, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_replay_proposal_views(items: list[FallbackReplayProposal]) -> list[FallbackReplayProposalView]:
    views: list[FallbackReplayProposalView] = []
    for item in items:
        views.append(to_fallback_replay_proposal_view(item))
    return views


def sum_fallback_replay_proposal_view(view: FallbackReplayProposalView) -> float:
    parsed_margin = float(view.margin)
    parsed_ceiling = float(view.ceiling)
    parsed_maximum = float(view.maximum)
    return parsed_margin + parsed_ceiling + parsed_maximum


def merge_fallback_replay_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_fallback_replay_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-replay-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def fallback_replay_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.38
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def fallback_replay_proposal_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
