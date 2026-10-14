"""Sync run policies: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class SyncRunPolicyStatus(StrEnum):
    """Where a sync run policy is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SyncRunPolicy:
    """One sync run policy, with what the planners need to act on it."""

    code: str
    name: str
    model_id: str
    maximum: float
    active: bool
    retries: int
    status: SyncRunPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunPolicyStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SyncRunPolicyStatus) -> bool:
        match self.status:
            case SyncRunPolicyStatus.DRAFT:
                match next_:
                    case SyncRunPolicyStatus.PENDING:
                        return True
                return False
            case SyncRunPolicyStatus.PENDING:
                match next_:
                    case SyncRunPolicyStatus.CLOSED:
                        return True
                return False
            case SyncRunPolicyStatus.ACTIVE:
                return next_ == SyncRunPolicyStatus.SUSPENDED
            case SyncRunPolicyStatus.SUSPENDED:
                return next_ == SyncRunPolicyStatus.CLOSED
        return False

    def move_to(self, next_: SyncRunPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'sync run policy'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.maximum * float(self.retries), 2)

    def copy(self) -> SyncRunPolicy:
        return SyncRunPolicy(
            code=self.code,
            name=self.name,
            model_id=self.model_id,
            maximum=self.maximum,
            active=self.active,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_sync_run_policy(code: str, name: str) -> SyncRunPolicy:
    """Starts a sync run policy in status draft."""
    return SyncRunPolicy(
        code=code,
        name=name,
        model_id="",
        maximum=0.0,
        active=False,
        retries=0,
        status=SyncRunPolicyStatus.DRAFT,
    )


class SyncRunPolicyStore(Protocol):
    """Keeps sync run policies by code."""

    def find(self, code: str) -> SyncRunPolicy | None: ...

    def save(self, item: SyncRunPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SyncRunPolicy]: ...


@dataclass
class MemorySyncRunPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SyncRunPolicy]
    order: list[str]

    def find(self, code: str) -> SyncRunPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SyncRunPolicy) -> None:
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

    def list(self) -> list[SyncRunPolicy]:
        out: list[SyncRunPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_sync_run_policy_store() -> SyncRunPolicyStore:
    return MemorySyncRunPolicyStore(items={}, order=[])


@dataclass
class CachedSyncRunPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySyncRunPolicyStore
    entries: dict[str, SyncRunPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SyncRunPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SyncRunPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SyncRunPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SyncRunPolicy]:
        return self.inner.list()


def new_cached_sync_run_policy_store(inner: MemorySyncRunPolicyStore, ttl: int, clock: Clock) -> SyncRunPolicyStore:
    return CachedSyncRunPolicyStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SyncRunPolicyQuery:
    """Selects sync run policies. Empty fields match all."""

    name: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: SyncRunPolicy) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SyncRunPolicy]) -> list[SyncRunPolicy]:
        matched: list[SyncRunPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_sync_run_policies(store: SyncRunPolicyStore, query: SyncRunPolicyQuery) -> list[SyncRunPolicy]:
    return query.apply(store.list())


class SyncRunPolicyAdjuster(Protocol):
    """One step of the sync run policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SyncRunPolicy, value: float) -> float: ...


@dataclass
class TieredSyncRunPolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SyncRunPolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedSyncRunPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SyncRunPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameSyncRunPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: SyncRunPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingSyncRunPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SyncRunPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapSyncRunPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SyncRunPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SyncRunPolicyRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: SyncRunPolicy, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class SyncRunPolicyEngine:
    """Runs the sync run policy steps in order and keeps a trace of each."""

    steps: list[SyncRunPolicyAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SyncRunPolicy) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SyncRunPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_sync_run_policy_engine(flags: Registry) -> SyncRunPolicyEngine:
    return SyncRunPolicyEngine(
        steps=[TieredSyncRunPolicyAdjuster(bounds=[298.0, 1894.0, 9072.0, 9411.0], rates=[1.04, 0.85, 1.01, 0.95]), FlaggedSyncRunPolicyAdjuster(flags=flags, flag="sync-run-policy-rolling", percent=7.5), NameSyncRunPolicyAdjuster(factors={"retail": 1.36, "central": 1.26, "west": 1.32}), RoundingSyncRunPolicyAdjuster(step=1.0), CapSyncRunPolicyAdjuster(cap=37194.0), SyncRunPolicyRetriesOffsetAdjuster(weight=1.12)],
        trace=[],
        floor=2.4,
        ceiling=57468.6,
    )


@dataclass
class SyncRunPolicyView:
    """How screens and exports show a sync run policy."""

    code: str
    name: str
    model_id_text: str
    maximum_text: str
    active_text: str
    retries: str
    status_label: str


def to_sync_run_policy_view(item: SyncRunPolicy) -> SyncRunPolicyView:
    return SyncRunPolicyView(
        code=item.code,
        name=truncate(item.name, 40),
        model_id_text=truncate(item.model_id, 120),
        maximum_text=format(item.maximum, ".2f"),
        active_text=f"{item.active}",
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_sync_run_policy_views(items: list[SyncRunPolicy]) -> list[SyncRunPolicyView]:
    views: list[SyncRunPolicyView] = []
    for item in items:
        views.append(to_sync_run_policy_view(item))
    return views


def sum_sync_run_policy_view(view: SyncRunPolicyView) -> float:
    parsed_maximum = float(view.maximum_text)
    parsed_retries = int(view.retries)
    return parsed_maximum + float(parsed_retries)


def normalize_sync_run_policy_code(code: str) -> str:
    """Puts a sync run policy code in its canonical SRP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SRP-"):
        return clean
    return f"SRP-{clean.replace(' ', '-')}"


def sync_run_policy_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
