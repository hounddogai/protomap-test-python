"""Capped topic bundles: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CappedTopicBundleStatus(StrEnum):
    """Where a capped topic bundle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CappedTopicBundle:
    """A capped topic bundle. Its code is unique within a tenant."""

    code: str
    label: str
    feature_name: str
    region: str
    floor_value: float
    status: CappedTopicBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedTopicBundleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CappedTopicBundleStatus) -> bool:
        match self.status:
            case CappedTopicBundleStatus.CREATED:
                return next_ == CappedTopicBundleStatus.VALIDATED or next_ == CappedTopicBundleStatus.RETIRED
            case CappedTopicBundleStatus.VALIDATED:
                return next_ == CappedTopicBundleStatus.PUBLISHED
            case CappedTopicBundleStatus.PUBLISHED:
                return next_ == CappedTopicBundleStatus.RETIRED
        return False

    def move_to(self, next_: CappedTopicBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped topic bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'capped topic bundle'} {self.code}"

    def measured_value(self) -> float:
        return self.floor_value

    def copy(self) -> CappedTopicBundle:
        return CappedTopicBundle(
            code=self.code,
            label=self.label,
            feature_name=self.feature_name,
            region=self.region,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_capped_topic_bundle(code: str, label: str) -> CappedTopicBundle:
    """Starts a capped topic bundle in status created."""
    return CappedTopicBundle(
        code=code,
        label=label,
        feature_name="",
        region="",
        floor_value=0.0,
        status=CappedTopicBundleStatus.CREATED,
    )


class CappedTopicBundleStore(Protocol):
    """Keeps capped topic bundles by code."""

    def find(self, code: str) -> CappedTopicBundle | None: ...

    def save(self, item: CappedTopicBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedTopicBundle]: ...


@dataclass
class MemoryCappedTopicBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedTopicBundle]
    order: list[str]

    def find(self, code: str) -> CappedTopicBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedTopicBundle) -> None:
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

    def list(self) -> list[CappedTopicBundle]:
        out: list[CappedTopicBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_topic_bundle_store() -> CappedTopicBundleStore:
    return MemoryCappedTopicBundleStore(items={}, order=[])


@dataclass
class CachedCappedTopicBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedTopicBundleStore
    entries: dict[str, CappedTopicBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedTopicBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedTopicBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedTopicBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedTopicBundle]:
        return self.inner.list()


def new_cached_capped_topic_bundle_store(
    inner: MemoryCappedTopicBundleStore,
    ttl: int,
    clock: Clock,
) -> CappedTopicBundleStore:
    return CachedCappedTopicBundleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CappedTopicBundleQuery:
    """Selects capped topic bundles. Empty fields match all."""

    region: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedTopicBundle) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedTopicBundle]) -> list[CappedTopicBundle]:
        matched: list[CappedTopicBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_topic_bundles(
    store: CappedTopicBundleStore,
    query: CappedTopicBundleQuery,
) -> list[CappedTopicBundle]:
    return query.apply(store.list())


class CappedTopicBundleFactor(Protocol):
    """One step of the capped topic bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedTopicBundle, value: float) -> float: ...


@dataclass
class PercentCappedTopicBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedTopicBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingCappedTopicBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedTopicBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredCappedTopicBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedTopicBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CappedTopicBundleEngine:
    """Runs the capped topic bundle steps in order and keeps a trace of each."""

    steps: list[CappedTopicBundleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedTopicBundle) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedTopicBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_topic_bundle_engine() -> CappedTopicBundleEngine:
    return CappedTopicBundleEngine(
        steps=[PercentCappedTopicBundleAdjuster(percent=-11.5), RoundingCappedTopicBundleAdjuster(step=1.0), TieredCappedTopicBundleAdjuster(bounds=[2398.0, 4677.0, 5650.0], rates=[1.04, 0.83, 1.02])],
        trace=[],
        floor=1.3,
        ceiling=87114.8,
    )


def probe_capped_topic_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-topic-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_capped_topic_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def capped_topic_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.55
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def capped_topic_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600
