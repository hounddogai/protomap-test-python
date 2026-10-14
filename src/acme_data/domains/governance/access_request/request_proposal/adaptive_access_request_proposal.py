"""Adaptive access request proposals: the record, its stores, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.purpose_schedule.fallback_purpose_plan import FallbackPurposePlan
from acme_data.domains.governance.purpose.purpose_schedule.weighted_purpose_digest import (
    weighted_purpose_digest_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveAccessRequestProposalStatus(StrEnum):
    """Where a adaptive access request proposal is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AdaptiveAccessRequestProposal:
    """A adaptive access request proposal. Its code is unique within a tenant."""

    code: str
    label: str
    freshness_hours: int
    drift: float
    currency: str
    contact_email: str
    phone: str
    status: AdaptiveAccessRequestProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveAccessRequestProposalStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveAccessRequestProposalStatus) -> bool:
        match self.status:
            case AdaptiveAccessRequestProposalStatus.OPEN:
                match next_:
                    case AdaptiveAccessRequestProposalStatus.IN_REVIEW | AdaptiveAccessRequestProposalStatus.RESOLVED:
                        return True
                return False
            case AdaptiveAccessRequestProposalStatus.IN_REVIEW:
                match next_:
                    case AdaptiveAccessRequestProposalStatus.RESOLVED:
                        return True
                return False
            case AdaptiveAccessRequestProposalStatus.RESOLVED:
                return next_ == AdaptiveAccessRequestProposalStatus.REOPENED or next_ == AdaptiveAccessRequestProposalStatus.ARCHIVED
            case AdaptiveAccessRequestProposalStatus.REOPENED:
                return next_ == AdaptiveAccessRequestProposalStatus.ARCHIVED
        return False

    def move_to(self, next_: AdaptiveAccessRequestProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive access request proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_volume(self) -> float:
        return round(self.drift * float(self.freshness_hours), 2)

    def copy(self) -> AdaptiveAccessRequestProposal:
        return AdaptiveAccessRequestProposal(
            code=self.code,
            label=self.label,
            freshness_hours=self.freshness_hours,
            drift=self.drift,
            currency=self.currency,
            contact_email=self.contact_email,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_access_request_proposal(code: str, label: str) -> AdaptiveAccessRequestProposal:
    """Starts a adaptive access request proposal in status open."""
    return AdaptiveAccessRequestProposal(
        code=code,
        label=label,
        freshness_hours=0,
        drift=0.0,
        currency="",
        contact_email="",
        phone="",
        status=AdaptiveAccessRequestProposalStatus.OPEN,
    )


class AdaptiveAccessRequestProposalStore(Protocol):
    """Keeps adaptive access request proposals by code."""

    def find(self, code: str) -> AdaptiveAccessRequestProposal | None: ...

    def save(self, item: AdaptiveAccessRequestProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveAccessRequestProposal]: ...


@dataclass
class MemoryAdaptiveAccessRequestProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveAccessRequestProposal]
    order: list[str]

    def find(self, code: str) -> AdaptiveAccessRequestProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveAccessRequestProposal) -> None:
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

    def list(self) -> list[AdaptiveAccessRequestProposal]:
        out: list[AdaptiveAccessRequestProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_access_request_proposal_store() -> AdaptiveAccessRequestProposalStore:
    return MemoryAdaptiveAccessRequestProposalStore(items={}, order=[])


@dataclass
class CachedAdaptiveAccessRequestProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveAccessRequestProposalStore
    entries: dict[str, AdaptiveAccessRequestProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveAccessRequestProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveAccessRequestProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveAccessRequestProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveAccessRequestProposal]:
        return self.inner.list()


def new_cached_adaptive_access_request_proposal_store(
    inner: MemoryAdaptiveAccessRequestProposalStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveAccessRequestProposalStore:
    return CachedAdaptiveAccessRequestProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveAccessRequestProposalQuery:
    """Selects adaptive access request proposals. Empty fields match all."""

    label: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveAccessRequestProposal) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveAccessRequestProposal]) -> list[AdaptiveAccessRequestProposal]:
        matched: list[AdaptiveAccessRequestProposal] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_access_request_proposals(
    store: AdaptiveAccessRequestProposalStore,
    query: AdaptiveAccessRequestProposalQuery,
) -> list[AdaptiveAccessRequestProposal]:
    return query.apply(store.list())


class AdaptiveAccessRequestProposalStep(Protocol):
    """One step of the adaptive access request proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveAccessRequestProposal, value: float) -> float: ...


@dataclass
class LabelAdaptiveAccessRequestProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: AdaptiveAccessRequestProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentAdaptiveAccessRequestProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveAccessRequestProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumAdaptiveAccessRequestProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveAccessRequestProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AdaptiveAccessRequestProposalEngine:
    """Runs the adaptive access request proposal steps in order and keeps a trace of each."""

    steps: list[AdaptiveAccessRequestProposalStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveAccessRequestProposal) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[AdaptiveAccessRequestProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_access_request_proposal_engine() -> AdaptiveAccessRequestProposalEngine:
    return AdaptiveAccessRequestProposalEngine(
        steps=[LabelAdaptiveAccessRequestProposalAdjuster(factors={"west": 1.39}), PercentAdaptiveAccessRequestProposalAdjuster(percent=-21.1), MinimumAdaptiveAccessRequestProposalAdjuster(minimum=35.1)],
        trace=[],
        floor=4.8,
        ceiling=54869.8,
    )


@dataclass
class AdaptiveAccessRequestProposalReport:
    """Totals of adaptive access request proposals by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_adaptive_access_request_proposal_report(
    title: str,
    items: list[AdaptiveAccessRequestProposal],
    clock: Clock,
) -> AdaptiveAccessRequestProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveAccessRequestProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def adaptive_access_request_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.64
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def adaptive_access_request_proposal_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_adaptive_access_request_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def adaptive_access_request_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 42375.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 42375.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_fallback_purpose_plans_for_proposal(items: list[FallbackPurposePlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_adaptive_access_request_proposals_from_plan(
    items: list[FallbackPurposePlan],
) -> list[AdaptiveAccessRequestProposal]:
    out: list[AdaptiveAccessRequestProposal] = []
    for item in items:
        derived = new_adaptive_access_request_proposal(item.code + "-draft", item.label())
        out.append(derived)
    return out


def classify_adaptive_access_request_proposal(item: AdaptiveAccessRequestProposal) -> float:
    return weighted_purpose_digest_weight(9, True)
