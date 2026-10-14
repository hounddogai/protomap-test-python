"""Legacy query cost reservations: the record, its stores, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.global_budget_item.strict_budget_milestone import (
    StrictBudgetMilestone,
    classify_strict_budget_milestone,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LegacyQueryCostReservationStatus(StrEnum):
    """Where a legacy query cost reservation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LegacyQueryCostReservation:
    """A legacy query cost reservation. Its code is unique within a tenant."""

    code: str
    title: str
    reviewer: str
    drift: float
    expires_at: int
    pinned: bool
    amount: float
    limit: int
    status: LegacyQueryCostReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyQueryCostReservationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LegacyQueryCostReservationStatus) -> bool:
        match self.status:
            case LegacyQueryCostReservationStatus.PLANNED:
                return next_ == LegacyQueryCostReservationStatus.CANCELLED
            case LegacyQueryCostReservationStatus.SCHEDULED:
                match next_:
                    case LegacyQueryCostReservationStatus.IN_PROGRESS:
                        return True
                return False
            case LegacyQueryCostReservationStatus.IN_PROGRESS:
                match next_:
                    case LegacyQueryCostReservationStatus.CANCELLED:
                        return True
                return False
            case LegacyQueryCostReservationStatus.COMPLETED:
                return next_ == LegacyQueryCostReservationStatus.CANCELLED
        return False

    def move_to(self, next_: LegacyQueryCostReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy query cost reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'legacy query cost reservation'} {self.code}"

    def weighted_volume(self) -> float:
        return round(float(self.limit) + self.amount, 2)

    def copy(self) -> LegacyQueryCostReservation:
        return LegacyQueryCostReservation(
            code=self.code,
            title=self.title,
            reviewer=self.reviewer,
            drift=self.drift,
            expires_at=self.expires_at,
            pinned=self.pinned,
            amount=self.amount,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_query_cost_reservation(code: str, title: str) -> LegacyQueryCostReservation:
    """Starts a legacy query cost reservation in status planned."""
    return LegacyQueryCostReservation(
        code=code,
        title=title,
        reviewer="",
        drift=0.0,
        expires_at=0,
        pinned=False,
        amount=0.0,
        limit=0,
        status=LegacyQueryCostReservationStatus.PLANNED,
    )


class LegacyQueryCostReservationStore(Protocol):
    """Keeps legacy query cost reservations by code."""

    def find(self, code: str) -> LegacyQueryCostReservation | None: ...

    def save(self, item: LegacyQueryCostReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyQueryCostReservation]: ...


@dataclass
class MemoryLegacyQueryCostReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyQueryCostReservation]
    order: list[str]

    def find(self, code: str) -> LegacyQueryCostReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyQueryCostReservation) -> None:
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

    def list(self) -> list[LegacyQueryCostReservation]:
        out: list[LegacyQueryCostReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_query_cost_reservation_store() -> LegacyQueryCostReservationStore:
    return MemoryLegacyQueryCostReservationStore(items={}, order=[])


@dataclass
class CachedLegacyQueryCostReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyQueryCostReservationStore
    entries: dict[str, LegacyQueryCostReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyQueryCostReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyQueryCostReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyQueryCostReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyQueryCostReservation]:
        return self.inner.list()


def new_cached_legacy_query_cost_reservation_store(
    inner: MemoryLegacyQueryCostReservationStore,
    ttl: int,
    clock: Clock,
) -> LegacyQueryCostReservationStore:
    return CachedLegacyQueryCostReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyQueryCostReservationQuery:
    """Selects legacy query cost reservations. Empty fields match all."""

    title: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyQueryCostReservation) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyQueryCostReservation]) -> list[LegacyQueryCostReservation]:
        matched: list[LegacyQueryCostReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_query_cost_reservations(
    store: LegacyQueryCostReservationStore,
    query: LegacyQueryCostReservationQuery,
) -> list[LegacyQueryCostReservation]:
    return query.apply(store.list())


class LegacyQueryCostReservationAdjuster(Protocol):
    """One step of the legacy query cost reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyQueryCostReservation, value: float) -> float: ...


@dataclass
class FlaggedLegacyQueryCostReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyQueryCostReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLegacyQueryCostReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyQueryCostReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LegacyQueryCostReservationExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: LegacyQueryCostReservation, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class LegacyQueryCostReservationEngine:
    """Runs the legacy query cost reservation steps in order and keeps a trace of each."""

    steps: list[LegacyQueryCostReservationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacyQueryCostReservation) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[LegacyQueryCostReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_query_cost_reservation_engine(flags: Registry) -> LegacyQueryCostReservationEngine:
    return LegacyQueryCostReservationEngine(
        steps=[FlaggedLegacyQueryCostReservationAdjuster(flags=flags, flag="legacy-query-cost-reservation-primary", percent=7.5), TieredLegacyQueryCostReservationAdjuster(bounds=[8190.0, 8900.0, 9307.0], rates=[1.08, 0.91, 0.91]), LegacyQueryCostReservationExpiresAtOffsetAdjuster(weight=1.58)],
        trace=[],
        floor=2.0,
        ceiling=90409.3,
    )


@dataclass
class LegacyQueryCostReservationView:
    """How screens and exports show a legacy query cost reservation."""

    code: str
    title: str
    reviewer: str
    drift: str
    expires_at_text: str
    pinned_text: str
    amount: str
    limit: str
    status_label: str


def to_legacy_query_cost_reservation_view(item: LegacyQueryCostReservation) -> LegacyQueryCostReservationView:
    return LegacyQueryCostReservationView(
        code=truncate(item.code, 120),
        title=item.title,
        reviewer=item.reviewer,
        drift=format(item.drift, ".2f"),
        expires_at_text=str(item.expires_at),
        pinned_text=f"{item.pinned}",
        amount=format(item.amount, ".2f"),
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_query_cost_reservation_views(
    items: list[LegacyQueryCostReservation],
) -> list[LegacyQueryCostReservationView]:
    views: list[LegacyQueryCostReservationView] = []
    for item in items:
        views.append(to_legacy_query_cost_reservation_view(item))
    return views


def sum_legacy_query_cost_reservation_view(view: LegacyQueryCostReservationView) -> float:
    parsed_drift = float(view.drift)
    parsed_expires_at = int(view.expires_at_text)
    parsed_amount = float(view.amount)
    return parsed_drift + float(parsed_expires_at) + parsed_amount


def probe_legacy_query_cost_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-query-cost-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_legacy_query_cost_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_query_cost_reservation_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_legacy_query_cost_reservation_code(code: str) -> str:
    """Puts a legacy query cost reservation code in its canonical LQCR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LQCR-"):
        return clean
    return f"LQCR-{clean.replace(' ', '-')}"


def summarize_strict_budget_milestones_for_reservation(items: list[StrictBudgetMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_legacy_query_cost_reservations_from_milestone(
    items: list[StrictBudgetMilestone],
) -> list[LegacyQueryCostReservation]:
    out: list[LegacyQueryCostReservation] = []
    for item in items:
        derived = new_legacy_query_cost_reservation(item.code + "-copy", item.label())
        out.append(derived)
    return out


def merge_legacy_query_cost_reservation(item: LegacyQueryCostReservation) -> str:
    return classify_strict_budget_milestone(item.weighted_volume())
