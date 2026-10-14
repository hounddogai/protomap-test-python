"""Capped certification windows: the record, its stores, calculation, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.manifests.global_domain_mapping import global_domain_mapping_weight
from acme_data.domains.catalogops.domain.manifests.primary_domain_manifest import PrimaryDomainManifest
from acme_data.domains.catalogops.tag_policy.capped_policy_preference.fallback_tag_policy_rollup import (
    normalize_fallback_tag_policy_rollup_code,
)
from acme_data.domains.catalogops.tag_policy.capped_policy_preference.legacy_tag_policy_target import (
    LegacyTagPolicyTarget,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class CappedCertificationWindowStatus(StrEnum):
    """Where a capped certification window is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CappedCertificationWindow:
    """The record of a capped certification window and its current status."""

    code: str
    label: str
    channel: str
    approved: bool
    ends_at: int
    visible: bool
    floor_value: float
    status: CappedCertificationWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedCertificationWindowStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CappedCertificationWindowStatus) -> bool:
        match self.status:
            case CappedCertificationWindowStatus.PLANNED:
                match next_:
                    case CappedCertificationWindowStatus.COMPLETED:
                        return True
                return False
            case CappedCertificationWindowStatus.SCHEDULED:
                return next_ == CappedCertificationWindowStatus.IN_PROGRESS or next_ == CappedCertificationWindowStatus.COMPLETED
            case CappedCertificationWindowStatus.IN_PROGRESS:
                return next_ == CappedCertificationWindowStatus.CANCELLED
            case CappedCertificationWindowStatus.COMPLETED:
                return next_ == CappedCertificationWindowStatus.CANCELLED
        return False

    def move_to(self, next_: CappedCertificationWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped certification window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_total(self) -> float:
        return round(self.floor_value * float(self.ends_at), 2)

    def copy(self) -> CappedCertificationWindow:
        return CappedCertificationWindow(
            code=self.code,
            label=self.label,
            channel=self.channel,
            approved=self.approved,
            ends_at=self.ends_at,
            visible=self.visible,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_capped_certification_window(code: str, label: str) -> CappedCertificationWindow:
    """Starts a capped certification window in status planned."""
    return CappedCertificationWindow(
        code=code,
        label=label,
        channel="",
        approved=False,
        ends_at=0,
        visible=False,
        floor_value=0.0,
        status=CappedCertificationWindowStatus.PLANNED,
    )


class CappedCertificationWindowStore(Protocol):
    """Keeps capped certification windows by code."""

    def find(self, code: str) -> CappedCertificationWindow | None: ...

    def save(self, item: CappedCertificationWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedCertificationWindow]: ...


@dataclass
class MemoryCappedCertificationWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedCertificationWindow]
    order: list[str]

    def find(self, code: str) -> CappedCertificationWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedCertificationWindow) -> None:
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

    def list(self) -> list[CappedCertificationWindow]:
        out: list[CappedCertificationWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_certification_window_store() -> CappedCertificationWindowStore:
    return MemoryCappedCertificationWindowStore(items={}, order=[])


@dataclass
class CachedCappedCertificationWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedCertificationWindowStore
    entries: dict[str, CappedCertificationWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedCertificationWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedCertificationWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedCertificationWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedCertificationWindow]:
        return self.inner.list()


def new_cached_capped_certification_window_store(
    inner: MemoryCappedCertificationWindowStore,
    ttl: int,
    clock: Clock,
) -> CappedCertificationWindowStore:
    return CachedCappedCertificationWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedCertificationWindowQuery:
    """Selects capped certification windows. Empty fields match all."""

    channel: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedCertificationWindow) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedCertificationWindow]) -> list[CappedCertificationWindow]:
        matched: list[CappedCertificationWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_certification_windows(
    store: CappedCertificationWindowStore,
    query: CappedCertificationWindowQuery,
) -> list[CappedCertificationWindow]:
    return query.apply(store.list())


class CappedCertificationWindowModifier(Protocol):
    """One step of the capped certification window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedCertificationWindow, value: float) -> float: ...


@dataclass
class FlaggedCappedCertificationWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedCertificationWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCappedCertificationWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedCertificationWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumCappedCertificationWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedCertificationWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedCertificationWindowEngine:
    """Runs the capped certification window steps in order and keeps a trace of each."""

    steps: list[CappedCertificationWindowModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedCertificationWindow) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedCertificationWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_certification_window_engine(flags: Registry) -> CappedCertificationWindowEngine:
    return CappedCertificationWindowEngine(
        steps=[FlaggedCappedCertificationWindowAdjuster(flags=flags, flag="capped-certification-window-regional", percent=-0.7), TieredCappedCertificationWindowAdjuster(bounds=[516.0, 3763.0], rates=[1.09, 1.07]), MinimumCappedCertificationWindowAdjuster(minimum=1.7)],
        trace=[],
        floor=1.5,
        ceiling=8744.4,
    )


def classify_capped_certification_window(score: float) -> str:
    """Names the band a capped certification window score falls in."""
    if score < 19.5:
        return "medium"
    if score < 65.8:
        return "ok"
    if score < 76.5:
        return "minimal"
    if score < 82.6:
        return "low"
    return "high"


def merge_capped_certification_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def capped_certification_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.52
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def capped_certification_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 54559.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 54559.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_primary_domain_manifests_for_window(items: list[PrimaryDomainManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_capped_certification_windows_from_manifest(
    items: list[PrimaryDomainManifest],
) -> list[CappedCertificationWindow]:
    out: list[CappedCertificationWindow] = []
    for item in items:
        derived = new_capped_certification_window(item.code + "-copy", item.label())
        out.append(derived)
    return out


def rank_capped_certification_window(item: CappedCertificationWindow) -> float:
    return global_domain_mapping_weight(6, True)


def summarize_legacy_tag_policy_targets_for_window(items: list[LegacyTagPolicyTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_capped_certification_windows_from_target(
    items: list[LegacyTagPolicyTarget],
) -> list[CappedCertificationWindow]:
    out: list[CappedCertificationWindow] = []
    for item in items:
        derived = new_capped_certification_window(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def reconcile_capped_certification_window(item: CappedCertificationWindow) -> str:
    return normalize_fallback_tag_policy_rollup_code(item.code)
