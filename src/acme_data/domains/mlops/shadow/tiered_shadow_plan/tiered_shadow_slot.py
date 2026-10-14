"""Tiered shadow slots: the record, its validation rules, stores, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.batched_view_draft.default_feature_view_summary import (
    DefaultFeatureViewSummary,
)
from acme_data.domains.mlops.feature_view.batched_view_draft.primary_feature_view_preference import (
    primary_feature_view_preference_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class TieredShadowSlotStatus(StrEnum):
    """Where a tiered shadow slot is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TieredShadowSlot:
    """A tiered shadow slot. Its code is unique within a tenant."""

    code: str
    name: str
    contact_email: str
    region: str
    updated_at: int
    status: TieredShadowSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredShadowSlotStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TieredShadowSlotStatus) -> bool:
        match self.status:
            case TieredShadowSlotStatus.OPEN:
                return next_ == TieredShadowSlotStatus.IN_REVIEW
            case TieredShadowSlotStatus.IN_REVIEW:
                match next_:
                    case TieredShadowSlotStatus.RESOLVED | TieredShadowSlotStatus.REOPENED:
                        return True
                return False
            case TieredShadowSlotStatus.RESOLVED:
                match next_:
                    case TieredShadowSlotStatus.ARCHIVED:
                        return True
                return False
            case TieredShadowSlotStatus.REOPENED:
                match next_:
                    case TieredShadowSlotStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredShadowSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered shadow slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'tiered shadow slot'} {self.code}"

    def measured_value(self) -> float:
        return float(self.updated_at)

    def copy(self) -> TieredShadowSlot:
        return TieredShadowSlot(
            code=self.code,
            name=self.name,
            contact_email=self.contact_email,
            region=self.region,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_tiered_shadow_slot(code: str, name: str) -> TieredShadowSlot:
    """Starts a tiered shadow slot in status open."""
    return TieredShadowSlot(
        code=code,
        name=name,
        contact_email="",
        region="",
        updated_at=0,
        status=TieredShadowSlotStatus.OPEN,
    )


class TieredShadowSlotRule(Protocol):
    """A rule a tiered shadow slot must pass. Check returns its problems, or none."""

    def check(self, item: TieredShadowSlot) -> list[str]: ...


@dataclass
class TieredShadowSlotNameLengthRule:
    max_length: int

    def check(self, item: TieredShadowSlot) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredShadowSlotRequiredContactEmailRule:
    message: str

    def check(self, item: TieredShadowSlot) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredShadowSlotRequiredNameRule:
    message: str

    def check(self, item: TieredShadowSlot) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredShadowSlotValidator:
    """Runs every rule of a tiered shadow slot."""

    rules: list[TieredShadowSlotRule]

    def validate(self, item: TieredShadowSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredShadowSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredShadowSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_shadow_slot_validator() -> TieredShadowSlotValidator:
    return TieredShadowSlotValidator(
        rules=[TieredShadowSlotNameLengthRule(max_length=64), TieredShadowSlotRequiredContactEmailRule(message="tiered shadow slot needs this field"), TieredShadowSlotRequiredNameRule(message="tiered shadow slot needs an entry")],
    )


class TieredShadowSlotStore(Protocol):
    """Keeps tiered shadow slots by code."""

    def find(self, code: str) -> TieredShadowSlot | None: ...

    def save(self, item: TieredShadowSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredShadowSlot]: ...


@dataclass
class MemoryTieredShadowSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredShadowSlot]
    order: list[str]

    def find(self, code: str) -> TieredShadowSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredShadowSlot) -> None:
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

    def list(self) -> list[TieredShadowSlot]:
        out: list[TieredShadowSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_shadow_slot_store() -> TieredShadowSlotStore:
    return MemoryTieredShadowSlotStore(items={}, order=[])


@dataclass
class CachedTieredShadowSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredShadowSlotStore
    entries: dict[str, TieredShadowSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredShadowSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredShadowSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredShadowSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredShadowSlot]:
        return self.inner.list()


def new_cached_tiered_shadow_slot_store(
    inner: MemoryTieredShadowSlotStore,
    ttl: int,
    clock: Clock,
) -> TieredShadowSlotStore:
    return CachedTieredShadowSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TieredShadowSlotQuery:
    """Selects tiered shadow slots. Empty fields match all."""

    region: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredShadowSlot) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredShadowSlot]) -> list[TieredShadowSlot]:
        matched: list[TieredShadowSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_shadow_slots(store: TieredShadowSlotStore, query: TieredShadowSlotQuery) -> list[TieredShadowSlot]:
    return query.apply(store.list())


class TieredShadowSlotStep(Protocol):
    """One step of the tiered shadow slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredShadowSlot, value: float) -> float: ...


@dataclass
class TieredShadowSlotUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: TieredShadowSlot, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class TieredTieredShadowSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredShadowSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingTieredShadowSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredShadowSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedTieredShadowSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredShadowSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredShadowSlotEngine:
    """Runs the tiered shadow slot steps in order and keeps a trace of each."""

    steps: list[TieredShadowSlotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredShadowSlot) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredShadowSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_shadow_slot_engine(flags: Registry) -> TieredShadowSlotEngine:
    return TieredShadowSlotEngine(
        steps=[TieredShadowSlotUpdatedAtOffsetAdjuster(weight=0.55), TieredTieredShadowSlotAdjuster(bounds=[4098.0, 6120.0, 8055.0], rates=[0.81, 0.81, 0.87]), RoundingTieredShadowSlotAdjuster(step=1.0), FlaggedTieredShadowSlotAdjuster(flags=flags, flag="tiered-shadow-slot-manual", percent=-2.6)],
        trace=[],
        floor=0.7,
        ceiling=88592.3,
    )


def tiered_shadow_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 5876.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 5876.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_tiered_shadow_slot_code(code: str) -> str:
    """Puts a tiered shadow slot code in its canonical TSS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TSS-"):
        return clean
    return f"TSS-{clean.replace(' ', '-')}"


def summarize_default_feature_view_summaries_for_slot(items: list[DefaultFeatureViewSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_tiered_shadow_slots_from_summary(items: list[DefaultFeatureViewSummary]) -> list[TieredShadowSlot]:
    out: list[TieredShadowSlot] = []
    for item in items:
        derived = new_tiered_shadow_slot(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def assign_tiered_shadow_slot(item: TieredShadowSlot) -> float:
    return primary_feature_view_preference_weight(8, True)
