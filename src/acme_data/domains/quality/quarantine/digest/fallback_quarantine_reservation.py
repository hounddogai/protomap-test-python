"""Fallback quarantine reservations: the record, its stores, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.expectation_agreement.adaptive_expectation_budget import (
    AdaptiveExpectationBudget,
)
from acme_data.domains.quality.expectation.expectation_agreement.expectation_bundle import expectation_bundle_bucket
from acme_data.domains.quality.rule_set.set_adjustment.scheduled_rule_set_mapping import ScheduledRuleSetMapping
from acme_data.domains.quality.rule_set.set_adjustment.tiered_rule_set_preference import (
    normalize_tiered_rule_set_preference_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackQuarantineReservationStatus(StrEnum):
    """Where a fallback quarantine reservation is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FallbackQuarantineReservation:
    """One fallback quarantine reservation, with what the planners need to act on it."""

    code: str
    title: str
    category: str
    null_ratio: float
    owner_id: str
    segment: str
    budget: float
    updated_at: int
    status: FallbackQuarantineReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackQuarantineReservationStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackQuarantineReservationStatus) -> bool:
        match self.status:
            case FallbackQuarantineReservationStatus.REQUESTED:
                match next_:
                    case FallbackQuarantineReservationStatus.GRANTED:
                        return True
                return False
            case FallbackQuarantineReservationStatus.GRANTED:
                match next_:
                    case FallbackQuarantineReservationStatus.REVOKED:
                        return True
                return False
            case FallbackQuarantineReservationStatus.REVOKED:
                match next_:
                    case FallbackQuarantineReservationStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackQuarantineReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback quarantine reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_volume(self) -> float:
        return round(self.budget - float(self.updated_at), 2)

    def copy(self) -> FallbackQuarantineReservation:
        return FallbackQuarantineReservation(
            code=self.code,
            title=self.title,
            category=self.category,
            null_ratio=self.null_ratio,
            owner_id=self.owner_id,
            segment=self.segment,
            budget=self.budget,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_fallback_quarantine_reservation(code: str, title: str) -> FallbackQuarantineReservation:
    """Starts a fallback quarantine reservation in status requested."""
    return FallbackQuarantineReservation(
        code=code,
        title=title,
        category="",
        null_ratio=0.0,
        owner_id="",
        segment="",
        budget=0.0,
        updated_at=0,
        status=FallbackQuarantineReservationStatus.REQUESTED,
    )


class FallbackQuarantineReservationStore(Protocol):
    """Keeps fallback quarantine reservations by code."""

    def find(self, code: str) -> FallbackQuarantineReservation | None: ...

    def save(self, item: FallbackQuarantineReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackQuarantineReservation]: ...


@dataclass
class MemoryFallbackQuarantineReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackQuarantineReservation]
    order: list[str]

    def find(self, code: str) -> FallbackQuarantineReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackQuarantineReservation) -> None:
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

    def list(self) -> list[FallbackQuarantineReservation]:
        out: list[FallbackQuarantineReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_quarantine_reservation_store() -> FallbackQuarantineReservationStore:
    return MemoryFallbackQuarantineReservationStore(items={}, order=[])


@dataclass
class CachedFallbackQuarantineReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackQuarantineReservationStore
    entries: dict[str, FallbackQuarantineReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackQuarantineReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackQuarantineReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackQuarantineReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackQuarantineReservation]:
        return self.inner.list()


def new_cached_fallback_quarantine_reservation_store(
    inner: MemoryFallbackQuarantineReservationStore,
    ttl: int,
    clock: Clock,
) -> FallbackQuarantineReservationStore:
    return CachedFallbackQuarantineReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackQuarantineReservationQuery:
    """Selects fallback quarantine reservations. Empty fields match all."""

    category: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackQuarantineReservation) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackQuarantineReservation]) -> list[FallbackQuarantineReservation]:
        matched: list[FallbackQuarantineReservation] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_quarantine_reservations(
    store: FallbackQuarantineReservationStore,
    query: FallbackQuarantineReservationQuery,
) -> list[FallbackQuarantineReservation]:
    return query.apply(store.list())


class FallbackQuarantineReservationModifier(Protocol):
    """One step of the fallback quarantine reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackQuarantineReservation, value: float) -> float: ...


@dataclass
class MinimumFallbackQuarantineReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackQuarantineReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedFallbackQuarantineReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackQuarantineReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CategoryFallbackQuarantineReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: FallbackQuarantineReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentFallbackQuarantineReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackQuarantineReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingFallbackQuarantineReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackQuarantineReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FallbackQuarantineReservationEngine:
    """Runs the fallback quarantine reservation steps in order and keeps a trace of each."""

    steps: list[FallbackQuarantineReservationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FallbackQuarantineReservation) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackQuarantineReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_fallback_quarantine_reservation_engine(flags: Registry) -> FallbackQuarantineReservationEngine:
    return FallbackQuarantineReservationEngine(
        steps=[MinimumFallbackQuarantineReservationAdjuster(minimum=37.4), FlaggedFallbackQuarantineReservationAdjuster(flags=flags, flag="fallback-quarantine-reservation-strict", percent=-1.4), CategoryFallbackQuarantineReservationAdjuster(factors={"central": 1.28, "online": 1.08, "east": 0.78}), PercentFallbackQuarantineReservationAdjuster(percent=6.0), RoundingFallbackQuarantineReservationAdjuster(step=0.1)],
        trace=[],
        floor=1.1,
        ceiling=27784.3,
    )


@dataclass
class FallbackQuarantineReservationView:
    """How screens and exports show a fallback quarantine reservation."""

    code: str
    title: str
    category: str
    null_ratio_text: str
    owner_id: str
    segment_text: str
    budget: str
    updated_at: str
    status_label: str


def to_fallback_quarantine_reservation_view(
    item: FallbackQuarantineReservation,
) -> FallbackQuarantineReservationView:
    return FallbackQuarantineReservationView(
        code=item.code,
        title=item.title,
        category=item.category,
        null_ratio_text=format(item.null_ratio, ".2f"),
        owner_id=truncate(item.owner_id, 40),
        segment_text=item.segment,
        budget=format(item.budget, ".2f"),
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_quarantine_reservation_views(
    items: list[FallbackQuarantineReservation],
) -> list[FallbackQuarantineReservationView]:
    views: list[FallbackQuarantineReservationView] = []
    for item in items:
        views.append(to_fallback_quarantine_reservation_view(item))
    return views


def sum_fallback_quarantine_reservation_view(view: FallbackQuarantineReservationView) -> float:
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_budget = float(view.budget)
    parsed_updated_at = int(view.updated_at)
    return parsed_null_ratio + parsed_budget + float(parsed_updated_at)


@dataclass
class FallbackQuarantineReservationReport:
    """Totals of fallback quarantine reservations by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_fallback_quarantine_reservation_report(
    title: str,
    items: list[FallbackQuarantineReservation],
    clock: Clock,
) -> FallbackQuarantineReservationReport:
    groups: dict[str, list[FallbackQuarantineReservation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackQuarantineReservation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return FallbackQuarantineReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_fallback_quarantine_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-quarantine-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def fallback_quarantine_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.2
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_fallback_quarantine_reservation_code(code: str) -> str:
    """Puts a fallback quarantine reservation code in its canonical FQR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FQR-"):
        return clean
    return f"FQR-{clean.replace(' ', '-')}"


def merge_fallback_quarantine_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_adaptive_expectation_budgets_for_reservation(
    items: list[AdaptiveExpectationBudget],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_fallback_quarantine_reservations_from_budget(
    items: list[AdaptiveExpectationBudget],
) -> list[FallbackQuarantineReservation]:
    out: list[FallbackQuarantineReservation] = []
    for item in items:
        derived = new_fallback_quarantine_reservation(item.code + "-draft", item.label())
        out.append(derived)
    return out


def assign_fallback_quarantine_reservation(item: FallbackQuarantineReservation) -> str:
    return expectation_bundle_bucket(item.weighted_volume())


def summarize_scheduled_rule_set_mappings_for_reservation(items: list[ScheduledRuleSetMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_fallback_quarantine_reservations_from_mapping(
    items: list[ScheduledRuleSetMapping],
) -> list[FallbackQuarantineReservation]:
    out: list[FallbackQuarantineReservation] = []
    for item in items:
        derived = new_fallback_quarantine_reservation(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def resolve_fallback_quarantine_reservation(item: FallbackQuarantineReservation) -> str:
    return normalize_tiered_rule_set_preference_code(item.code)
