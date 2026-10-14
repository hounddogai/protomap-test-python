"""Fallback storage tier bundles: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class FallbackStorageTierBundleStatus(StrEnum):
    """Where a fallback storage tier bundle is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FallbackStorageTierBundle:
    """The record of a fallback storage tier bundle and its current status."""

    code: str
    title: str
    model_id: str
    quantity: int
    sample_rate: float
    cost: float
    floor_value: float
    channel: str
    approved: bool
    category: str
    row_count: int
    status: FallbackStorageTierBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackStorageTierBundleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FallbackStorageTierBundleStatus) -> bool:
        match self.status:
            case FallbackStorageTierBundleStatus.OPEN:
                match next_:
                    case FallbackStorageTierBundleStatus.RESOLVED:
                        return True
                return False
            case FallbackStorageTierBundleStatus.IN_REVIEW:
                return next_ == FallbackStorageTierBundleStatus.ARCHIVED
            case FallbackStorageTierBundleStatus.RESOLVED:
                match next_:
                    case FallbackStorageTierBundleStatus.ARCHIVED:
                        return True
                return False
            case FallbackStorageTierBundleStatus.REOPENED:
                match next_:
                    case FallbackStorageTierBundleStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackStorageTierBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback storage tier bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_load(self) -> float:
        return round(self.floor_value * float(self.quantity), 2)

    def copy(self) -> FallbackStorageTierBundle:
        return FallbackStorageTierBundle(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            quantity=self.quantity,
            sample_rate=self.sample_rate,
            cost=self.cost,
            floor_value=self.floor_value,
            channel=self.channel,
            approved=self.approved,
            category=self.category,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_fallback_storage_tier_bundle(code: str, title: str) -> FallbackStorageTierBundle:
    """Starts a fallback storage tier bundle in status open."""
    return FallbackStorageTierBundle(
        code=code,
        title=title,
        model_id="",
        quantity=0,
        sample_rate=0.0,
        cost=0.0,
        floor_value=0.0,
        channel="",
        approved=False,
        category="",
        row_count=0,
        status=FallbackStorageTierBundleStatus.OPEN,
    )


class FallbackStorageTierBundleStore(Protocol):
    """Keeps fallback storage tier bundles by code."""

    def find(self, code: str) -> FallbackStorageTierBundle | None: ...

    def save(self, item: FallbackStorageTierBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackStorageTierBundle]: ...


@dataclass
class MemoryFallbackStorageTierBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackStorageTierBundle]
    order: list[str]

    def find(self, code: str) -> FallbackStorageTierBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackStorageTierBundle) -> None:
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

    def list(self) -> list[FallbackStorageTierBundle]:
        out: list[FallbackStorageTierBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_storage_tier_bundle_store() -> FallbackStorageTierBundleStore:
    return MemoryFallbackStorageTierBundleStore(items={}, order=[])


@dataclass
class CachedFallbackStorageTierBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackStorageTierBundleStore
    entries: dict[str, FallbackStorageTierBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackStorageTierBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackStorageTierBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackStorageTierBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackStorageTierBundle]:
        return self.inner.list()


def new_cached_fallback_storage_tier_bundle_store(
    inner: MemoryFallbackStorageTierBundleStore,
    ttl: int,
    clock: Clock,
) -> FallbackStorageTierBundleStore:
    return CachedFallbackStorageTierBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackStorageTierBundleQuery:
    """Selects fallback storage tier bundles. Empty fields match all."""

    channel: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackStorageTierBundle) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackStorageTierBundle]) -> list[FallbackStorageTierBundle]:
        matched: list[FallbackStorageTierBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_storage_tier_bundles(
    store: FallbackStorageTierBundleStore,
    query: FallbackStorageTierBundleQuery,
) -> list[FallbackStorageTierBundle]:
    return query.apply(store.list())


class FallbackStorageTierBundleModifier(Protocol):
    """One step of the fallback storage tier bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackStorageTierBundle, value: float) -> float: ...


@dataclass
class FlaggedFallbackStorageTierBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackStorageTierBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackStorageTierBundleRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: FallbackStorageTierBundle, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class RoundingFallbackStorageTierBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackStorageTierBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FallbackStorageTierBundleEngine:
    """Runs the fallback storage tier bundle steps in order and keeps a trace of each."""

    steps: list[FallbackStorageTierBundleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackStorageTierBundle) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackStorageTierBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_storage_tier_bundle_engine(flags: Registry) -> FallbackStorageTierBundleEngine:
    return FallbackStorageTierBundleEngine(
        steps=[FlaggedFallbackStorageTierBundleAdjuster(flags=flags, flag="fallback-storage-tier-bundle-regional", percent=8.3), FallbackStorageTierBundleRowCountOffsetAdjuster(weight=0.28), RoundingFallbackStorageTierBundleAdjuster(step=0.05)],
        trace=[],
        floor=1.2,
        ceiling=50847.2,
    )


@dataclass
class FallbackStorageTierBundleView:
    """How screens and exports show a fallback storage tier bundle."""

    code: str
    title_text: str
    model_id: str
    quantity: str
    sample_rate_text: str
    cost: str
    floor_value: str
    channel: str
    approved: str
    category: str
    row_count_text: str
    status_label: str


def to_fallback_storage_tier_bundle_view(item: FallbackStorageTierBundle) -> FallbackStorageTierBundleView:
    return FallbackStorageTierBundleView(
        code=item.code,
        title_text=truncate(item.title, 64),
        model_id=item.model_id,
        quantity=str(item.quantity),
        sample_rate_text=format(item.sample_rate, ".2f"),
        cost=format(item.cost, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        channel=truncate(item.channel, 64),
        approved=f"{item.approved}",
        category=item.category,
        row_count_text=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_storage_tier_bundle_views(
    items: list[FallbackStorageTierBundle],
) -> list[FallbackStorageTierBundleView]:
    views: list[FallbackStorageTierBundleView] = []
    for item in items:
        views.append(to_fallback_storage_tier_bundle_view(item))
    return views


def sum_fallback_storage_tier_bundle_view(view: FallbackStorageTierBundleView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_cost = float(view.cost)
    return float(parsed_quantity) + parsed_sample_rate + parsed_cost


def probe_fallback_storage_tier_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-storage-tier-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_fallback_storage_tier_bundle_code(code: str) -> str:
    """Puts a fallback storage tier bundle code in its canonical FSTB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FSTB-"):
        return clean
    return f"FSTB-{clean.replace(' ', '-')}"
