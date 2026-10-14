"""Scheduled rollback bundles: the record, its stores, calculation, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.rollup.primary_rollback_rollup import primary_rollback_rollup_bucket
from acme_data.domains.mlops.rollback.rollup.rollback_agreement import RollbackAgreement
from acme_data.domains.mlops.shadow.claim.shadow_cycle import ShadowCycle
from acme_data.domains.mlops.shadow.claim.weighted_shadow_claim import normalize_weighted_shadow_claim_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class ScheduledRollbackBundleStatus(StrEnum):
    """Where a scheduled rollback bundle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledRollbackBundle:
    """One scheduled rollback bundle, with what the planners need to act on it."""

    code: str
    title: str
    approved: bool
    limit: int
    maximum: float
    status: ScheduledRollbackBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledRollbackBundleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledRollbackBundleStatus) -> bool:
        match self.status:
            case ScheduledRollbackBundleStatus.REQUESTED:
                return next_ == ScheduledRollbackBundleStatus.GRANTED or next_ == ScheduledRollbackBundleStatus.EXPIRED
            case ScheduledRollbackBundleStatus.GRANTED:
                match next_:
                    case ScheduledRollbackBundleStatus.EXPIRED:
                        return True
                return False
            case ScheduledRollbackBundleStatus.REVOKED:
                match next_:
                    case ScheduledRollbackBundleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledRollbackBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled rollback bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_load(self) -> float:
        return round(float(self.limit) + self.maximum, 2)

    def copy(self) -> ScheduledRollbackBundle:
        return ScheduledRollbackBundle(
            code=self.code,
            title=self.title,
            approved=self.approved,
            limit=self.limit,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_rollback_bundle(code: str, title: str) -> ScheduledRollbackBundle:
    """Starts a scheduled rollback bundle in status requested."""
    return ScheduledRollbackBundle(
        code=code,
        title=title,
        approved=False,
        limit=0,
        maximum=0.0,
        status=ScheduledRollbackBundleStatus.REQUESTED,
    )


class ScheduledRollbackBundleStore(Protocol):
    """Keeps scheduled rollback bundles by code."""

    def find(self, code: str) -> ScheduledRollbackBundle | None: ...

    def save(self, item: ScheduledRollbackBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledRollbackBundle]: ...


@dataclass
class MemoryScheduledRollbackBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledRollbackBundle]
    order: list[str]

    def find(self, code: str) -> ScheduledRollbackBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledRollbackBundle) -> None:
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

    def list(self) -> list[ScheduledRollbackBundle]:
        out: list[ScheduledRollbackBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_rollback_bundle_store() -> ScheduledRollbackBundleStore:
    return MemoryScheduledRollbackBundleStore(items={}, order=[])


@dataclass
class CachedScheduledRollbackBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledRollbackBundleStore
    entries: dict[str, ScheduledRollbackBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledRollbackBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledRollbackBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledRollbackBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledRollbackBundle]:
        return self.inner.list()


def new_cached_scheduled_rollback_bundle_store(
    inner: MemoryScheduledRollbackBundleStore,
    ttl: int,
    clock: Clock,
) -> ScheduledRollbackBundleStore:
    return CachedScheduledRollbackBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledRollbackBundleQuery:
    """Selects scheduled rollback bundles. Empty fields match all."""

    title: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledRollbackBundle) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledRollbackBundle]) -> list[ScheduledRollbackBundle]:
        matched: list[ScheduledRollbackBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_rollback_bundles(
    store: ScheduledRollbackBundleStore,
    query: ScheduledRollbackBundleQuery,
) -> list[ScheduledRollbackBundle]:
    return query.apply(store.list())


class ScheduledRollbackBundleStep(Protocol):
    """One step of the scheduled rollback bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledRollbackBundle, value: float) -> float: ...


@dataclass
class ScheduledRollbackBundleMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: ScheduledRollbackBundle, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class TieredScheduledRollbackBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledRollbackBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingScheduledRollbackBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledRollbackBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ScheduledRollbackBundleEngine:
    """Runs the scheduled rollback bundle steps in order and keeps a trace of each."""

    steps: list[ScheduledRollbackBundleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledRollbackBundle) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledRollbackBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_rollback_bundle_engine() -> ScheduledRollbackBundleEngine:
    return ScheduledRollbackBundleEngine(
        steps=[ScheduledRollbackBundleMaximumOffsetAdjuster(weight=1.76), TieredScheduledRollbackBundleAdjuster(bounds=[4145.0, 5267.0, 6130.0, 9458.0], rates=[1.14, 1.04, 0.88, 0.86]), RoundingScheduledRollbackBundleAdjuster(step=5.0)],
        trace=[],
        floor=1.4,
        ceiling=37654.0,
    )


def scheduled_rollback_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.06
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def scheduled_rollback_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def summarize_rollback_agreements_for_bundle(items: list[RollbackAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_scheduled_rollback_bundles_from_agreement(
    items: list[RollbackAgreement],
) -> list[ScheduledRollbackBundle]:
    out: list[ScheduledRollbackBundle] = []
    for item in items:
        derived = new_scheduled_rollback_bundle(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def plan_scheduled_rollback_bundle(item: ScheduledRollbackBundle) -> str:
    return primary_rollback_rollup_bucket(item.weighted_load())


def summarize_shadow_cycles_for_bundle(items: list[ShadowCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_scheduled_rollback_bundles_from_cycle(items: list[ShadowCycle]) -> list[ScheduledRollbackBundle]:
    out: list[ScheduledRollbackBundle] = []
    for item in items:
        derived = new_scheduled_rollback_bundle(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def settle_scheduled_rollback_bundle(item: ScheduledRollbackBundle) -> str:
    return normalize_weighted_shadow_claim_code(item.code)
