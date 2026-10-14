"""Strict purpose proposals: the record, its stores, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.notice.fallback_purpose_policy import FallbackPurposePolicy
from acme_data.domains.governance.purpose.notice.purpose_proposal import classify_purpose_proposal
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class StrictPurposeProposalStatus(StrEnum):
    """Where a strict purpose proposal is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StrictPurposeProposal:
    """A strict purpose proposal as the purpose team keeps it."""

    code: str
    title: str
    accuracy: float
    updated_at: int
    checksum: str
    threshold: float
    attributes: dict[str, str]
    ends_at: int
    status: StrictPurposeProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictPurposeProposalStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StrictPurposeProposalStatus) -> bool:
        match self.status:
            case StrictPurposeProposalStatus.DRAFT:
                return next_ == StrictPurposeProposalStatus.SUSPENDED
            case StrictPurposeProposalStatus.PENDING:
                match next_:
                    case StrictPurposeProposalStatus.ACTIVE | StrictPurposeProposalStatus.SUSPENDED:
                        return True
                return False
            case StrictPurposeProposalStatus.ACTIVE:
                match next_:
                    case StrictPurposeProposalStatus.SUSPENDED | StrictPurposeProposalStatus.CLOSED:
                        return True
                return False
            case StrictPurposeProposalStatus.SUSPENDED:
                match next_:
                    case StrictPurposeProposalStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictPurposeProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict purpose proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_total(self) -> float:
        return round(float(self.updated_at) + self.threshold, 2)

    def copy(self) -> StrictPurposeProposal:
        return StrictPurposeProposal(
            code=self.code,
            title=self.title,
            accuracy=self.accuracy,
            updated_at=self.updated_at,
            checksum=self.checksum,
            threshold=self.threshold,
            attributes=self.attributes,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_purpose_proposal(code: str, title: str) -> StrictPurposeProposal:
    """Starts a strict purpose proposal in status draft."""
    return StrictPurposeProposal(
        code=code,
        title=title,
        accuracy=0.0,
        updated_at=0,
        checksum="",
        threshold=0.0,
        attributes={},
        ends_at=0,
        status=StrictPurposeProposalStatus.DRAFT,
    )


class StrictPurposeProposalStore(Protocol):
    """Keeps strict purpose proposals by code."""

    def find(self, code: str) -> StrictPurposeProposal | None: ...

    def save(self, item: StrictPurposeProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictPurposeProposal]: ...


@dataclass
class MemoryStrictPurposeProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictPurposeProposal]
    order: list[str]

    def find(self, code: str) -> StrictPurposeProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictPurposeProposal) -> None:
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

    def list(self) -> list[StrictPurposeProposal]:
        out: list[StrictPurposeProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_purpose_proposal_store() -> StrictPurposeProposalStore:
    return MemoryStrictPurposeProposalStore(items={}, order=[])


@dataclass
class CachedStrictPurposeProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictPurposeProposalStore
    entries: dict[str, StrictPurposeProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictPurposeProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictPurposeProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictPurposeProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictPurposeProposal]:
        return self.inner.list()


def new_cached_strict_purpose_proposal_store(
    inner: MemoryStrictPurposeProposalStore,
    ttl: int,
    clock: Clock,
) -> StrictPurposeProposalStore:
    return CachedStrictPurposeProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictPurposeProposalQuery:
    """Selects strict purpose proposals. Empty fields match all."""

    title: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictPurposeProposal) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictPurposeProposal]) -> list[StrictPurposeProposal]:
        matched: list[StrictPurposeProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_purpose_proposals(
    store: StrictPurposeProposalStore,
    query: StrictPurposeProposalQuery,
) -> list[StrictPurposeProposal]:
    return query.apply(store.list())


class StrictPurposeProposalFactor(Protocol):
    """One step of the strict purpose proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictPurposeProposal, value: float) -> float: ...


@dataclass
class MinimumStrictPurposeProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictPurposeProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleStrictPurposeProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: StrictPurposeProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedStrictPurposeProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictPurposeProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictPurposeProposalThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: StrictPurposeProposal, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class TieredStrictPurposeProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictPurposeProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapStrictPurposeProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictPurposeProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StrictPurposeProposalEngine:
    """Runs the strict purpose proposal steps in order and keeps a trace of each."""

    steps: list[StrictPurposeProposalFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictPurposeProposal) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictPurposeProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_purpose_proposal_engine(flags: Registry) -> StrictPurposeProposalEngine:
    return StrictPurposeProposalEngine(
        steps=[MinimumStrictPurposeProposalAdjuster(minimum=21.6), TitleStrictPurposeProposalAdjuster(factors={"west": 0.74, "retail": 0.92}), FlaggedStrictPurposeProposalAdjuster(flags=flags, flag="strict-purpose-proposal-strict", percent=-3.4), StrictPurposeProposalThresholdOffsetAdjuster(weight=1.31), TieredStrictPurposeProposalAdjuster(bounds=[2636.0, 3393.0, 6274.0, 7902.0], rates=[0.9, 1.02, 0.8, 1.18]), CapStrictPurposeProposalAdjuster(cap=31438.0)],
        trace=[],
        floor=2.8,
        ceiling=69269.9,
    )


@dataclass
class StrictPurposeProposalView:
    """How screens and exports show a strict purpose proposal."""

    code: str
    title: str
    accuracy_text: str
    updated_at: str
    checksum_text: str
    threshold_text: str
    ends_at: str
    status_label: str


def to_strict_purpose_proposal_view(item: StrictPurposeProposal) -> StrictPurposeProposalView:
    return StrictPurposeProposalView(
        code=item.code,
        title=item.title,
        accuracy_text=format(item.accuracy, ".2f"),
        updated_at=str(item.updated_at),
        checksum_text=item.checksum,
        threshold_text=format(item.threshold, ".2f"),
        ends_at=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_strict_purpose_proposal_views(items: list[StrictPurposeProposal]) -> list[StrictPurposeProposalView]:
    views: list[StrictPurposeProposalView] = []
    for item in items:
        views.append(to_strict_purpose_proposal_view(item))
    return views


def sum_strict_purpose_proposal_view(view: StrictPurposeProposalView) -> float:
    parsed_accuracy = float(view.accuracy_text)
    parsed_updated_at = int(view.updated_at)
    parsed_threshold = float(view.threshold_text)
    return parsed_accuracy + float(parsed_updated_at) + parsed_threshold


def classify_strict_purpose_proposal(score: float) -> str:
    """Names the band a strict purpose proposal score falls in."""
    if score < 3.1:
        return "medium"
    if score < 32.8:
        return "critical"
    if score < 63.9:
        return "high"
    if score < 81.0:
        return "ok"
    return "watch"


def normalize_strict_purpose_proposal_code(code: str) -> str:
    """Puts a strict purpose proposal code in its canonical SPP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SPP-"):
        return clean
    return f"SPP-{clean.replace(' ', '-')}"


def strict_purpose_proposal_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def strict_purpose_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 9222.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 9222.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_fallback_purpose_policies_for_proposal(items: list[FallbackPurposePolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_strict_purpose_proposals_from_policy(items: list[FallbackPurposePolicy]) -> list[StrictPurposeProposal]:
    out: list[StrictPurposeProposal] = []
    for item in items:
        derived = new_strict_purpose_proposal(item.code + "-plan", item.label())
        out.append(derived)
    return out


def rank_strict_purpose_proposal(item: StrictPurposeProposal) -> str:
    return classify_purpose_proposal(item.net_total())
