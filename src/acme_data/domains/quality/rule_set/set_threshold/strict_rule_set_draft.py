"""Strict rule set drafts: the record, its stores, calculation, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.incident_manifest.weighted_incident_reservation import (
    WeightedIncidentReservation,
    normalize_weighted_incident_reservation_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class StrictRuleSetDraftStatus(StrEnum):
    """Where a strict rule set draft is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictRuleSetDraft:
    """The record of a strict rule set draft and its current status."""

    code: str
    name: str
    timezone: str
    owner_id: str
    phone: str
    score: float
    status: StrictRuleSetDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictRuleSetDraftStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictRuleSetDraftStatus) -> bool:
        match self.status:
            case StrictRuleSetDraftStatus.OPEN:
                return next_ == StrictRuleSetDraftStatus.RESOLVED or next_ == StrictRuleSetDraftStatus.REOPENED
            case StrictRuleSetDraftStatus.IN_REVIEW:
                match next_:
                    case StrictRuleSetDraftStatus.REOPENED:
                        return True
                return False
            case StrictRuleSetDraftStatus.RESOLVED:
                return next_ == StrictRuleSetDraftStatus.ARCHIVED
            case StrictRuleSetDraftStatus.REOPENED:
                return next_ == StrictRuleSetDraftStatus.ARCHIVED
        return False

    def move_to(self, next_: StrictRuleSetDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict rule set draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> StrictRuleSetDraft:
        return StrictRuleSetDraft(
            code=self.code,
            name=self.name,
            timezone=self.timezone,
            owner_id=self.owner_id,
            phone=self.phone,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_rule_set_draft(code: str, name: str) -> StrictRuleSetDraft:
    """Starts a strict rule set draft in status open."""
    return StrictRuleSetDraft(
        code=code,
        name=name,
        timezone="",
        owner_id="",
        phone="",
        score=0.0,
        status=StrictRuleSetDraftStatus.OPEN,
    )


class StrictRuleSetDraftStore(Protocol):
    """Keeps strict rule set drafts by code."""

    def find(self, code: str) -> StrictRuleSetDraft | None: ...

    def save(self, item: StrictRuleSetDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictRuleSetDraft]: ...


@dataclass
class MemoryStrictRuleSetDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictRuleSetDraft]
    order: list[str]

    def find(self, code: str) -> StrictRuleSetDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictRuleSetDraft) -> None:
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

    def list(self) -> list[StrictRuleSetDraft]:
        out: list[StrictRuleSetDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_rule_set_draft_store() -> StrictRuleSetDraftStore:
    return MemoryStrictRuleSetDraftStore(items={}, order=[])


@dataclass
class CachedStrictRuleSetDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictRuleSetDraftStore
    entries: dict[str, StrictRuleSetDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictRuleSetDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictRuleSetDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictRuleSetDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictRuleSetDraft]:
        return self.inner.list()


def new_cached_strict_rule_set_draft_store(
    inner: MemoryStrictRuleSetDraftStore,
    ttl: int,
    clock: Clock,
) -> StrictRuleSetDraftStore:
    return CachedStrictRuleSetDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictRuleSetDraftQuery:
    """Selects strict rule set drafts. Empty fields match all."""

    name: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictRuleSetDraft) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictRuleSetDraft]) -> list[StrictRuleSetDraft]:
        matched: list[StrictRuleSetDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_rule_set_drafts(
    store: StrictRuleSetDraftStore,
    query: StrictRuleSetDraftQuery,
) -> list[StrictRuleSetDraft]:
    return query.apply(store.list())


class StrictRuleSetDraftModifier(Protocol):
    """One step of the strict rule set draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictRuleSetDraft, value: float) -> float: ...


@dataclass
class PercentStrictRuleSetDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictRuleSetDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedStrictRuleSetDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictRuleSetDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumStrictRuleSetDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictRuleSetDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredStrictRuleSetDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictRuleSetDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StrictRuleSetDraftEngine:
    """Runs the strict rule set draft steps in order and keeps a trace of each."""

    steps: list[StrictRuleSetDraftModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictRuleSetDraft) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictRuleSetDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_rule_set_draft_engine(flags: Registry) -> StrictRuleSetDraftEngine:
    return StrictRuleSetDraftEngine(
        steps=[PercentStrictRuleSetDraftAdjuster(percent=-1.8), FlaggedStrictRuleSetDraftAdjuster(flags=flags, flag="strict-rule-set-draft-scheduled", percent=-4.8), MinimumStrictRuleSetDraftAdjuster(minimum=11.1), TieredStrictRuleSetDraftAdjuster(bounds=[1515.0, 6465.0], rates=[1.19, 1.11])],
        trace=[],
        floor=4.1,
        ceiling=19351.7,
    )


def classify_strict_rule_set_draft(score: float) -> str:
    """Names the band a strict rule set draft score falls in."""
    if score < 7.3:
        return "watch"
    if score < 28.4:
        return "low"
    if score < 57.3:
        return "critical"
    return "medium"


def merge_strict_rule_set_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def strict_rule_set_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.28
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def strict_rule_set_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 63920.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 63920.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_weighted_incident_reservations_for_draft(
    items: list[WeightedIncidentReservation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_strict_rule_set_drafts_from_reservation(
    items: list[WeightedIncidentReservation],
) -> list[StrictRuleSetDraft]:
    out: list[StrictRuleSetDraft] = []
    for item in items:
        derived = new_strict_rule_set_draft(item.code + "-next", item.label())
        out.append(derived)
    return out


def apply_strict_rule_set_draft(item: StrictRuleSetDraft) -> str:
    return normalize_weighted_incident_reservation_code(item.code)
