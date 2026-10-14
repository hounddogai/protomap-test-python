"""Manual purpose bundles: the record, its stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ManualPurposeBundleStatus(StrEnum):
    """Where a manual purpose bundle is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualPurposeBundle:
    """A manual purpose bundle. Its code is unique within a tenant."""

    code: str
    title: str
    updated_at: int
    schema_version: int
    region: str
    ratio: float
    description: str
    retries: int
    timezone: str
    status: ManualPurposeBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualPurposeBundleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualPurposeBundleStatus) -> bool:
        match self.status:
            case ManualPurposeBundleStatus.NEW:
                return next_ == ManualPurposeBundleStatus.DONE or next_ == ManualPurposeBundleStatus.FAILED
            case ManualPurposeBundleStatus.QUEUED:
                return next_ == ManualPurposeBundleStatus.DONE
            case ManualPurposeBundleStatus.RUNNING:
                return next_ == ManualPurposeBundleStatus.DONE or next_ == ManualPurposeBundleStatus.FAILED
            case ManualPurposeBundleStatus.DONE:
                match next_:
                    case ManualPurposeBundleStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualPurposeBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual purpose bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{'manual purpose bundle'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.schema_version) + float(self.retries), 2)

    def copy(self) -> ManualPurposeBundle:
        return ManualPurposeBundle(
            code=self.code,
            title=self.title,
            updated_at=self.updated_at,
            schema_version=self.schema_version,
            region=self.region,
            ratio=self.ratio,
            description=self.description,
            retries=self.retries,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_manual_purpose_bundle(code: str, title: str) -> ManualPurposeBundle:
    """Starts a manual purpose bundle in status new."""
    return ManualPurposeBundle(
        code=code,
        title=title,
        updated_at=0,
        schema_version=0,
        region="",
        ratio=0.0,
        description="",
        retries=0,
        timezone="",
        status=ManualPurposeBundleStatus.NEW,
    )


class ManualPurposeBundleStore(Protocol):
    """Keeps manual purpose bundles by code."""

    def find(self, code: str) -> ManualPurposeBundle | None: ...

    def save(self, item: ManualPurposeBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualPurposeBundle]: ...


@dataclass
class MemoryManualPurposeBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualPurposeBundle]
    order: list[str]

    def find(self, code: str) -> ManualPurposeBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualPurposeBundle) -> None:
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

    def list(self) -> list[ManualPurposeBundle]:
        out: list[ManualPurposeBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_purpose_bundle_store() -> ManualPurposeBundleStore:
    return MemoryManualPurposeBundleStore(items={}, order=[])


@dataclass
class CachedManualPurposeBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualPurposeBundleStore
    entries: dict[str, ManualPurposeBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualPurposeBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualPurposeBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualPurposeBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualPurposeBundle]:
        return self.inner.list()


def new_cached_manual_purpose_bundle_store(
    inner: MemoryManualPurposeBundleStore,
    ttl: int,
    clock: Clock,
) -> ManualPurposeBundleStore:
    return CachedManualPurposeBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualPurposeBundleQuery:
    """Selects manual purpose bundles. Empty fields match all."""

    region: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualPurposeBundle) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualPurposeBundle]) -> list[ManualPurposeBundle]:
        matched: list[ManualPurposeBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_purpose_bundles(
    store: ManualPurposeBundleStore,
    query: ManualPurposeBundleQuery,
) -> list[ManualPurposeBundle]:
    return query.apply(store.list())


class ManualPurposeBundleModifier(Protocol):
    """One step of the manual purpose bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualPurposeBundle, value: float) -> float: ...


@dataclass
class ManualPurposeBundleRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: ManualPurposeBundle, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class RoundingManualPurposeBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualPurposeBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredManualPurposeBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualPurposeBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionManualPurposeBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: ManualPurposeBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedManualPurposeBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualPurposeBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentManualPurposeBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualPurposeBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualPurposeBundleEngine:
    """Runs the manual purpose bundle steps in order and keeps a trace of each."""

    steps: list[ManualPurposeBundleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualPurposeBundle) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[ManualPurposeBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_purpose_bundle_engine(flags: Registry) -> ManualPurposeBundleEngine:
    return ManualPurposeBundleEngine(
        steps=[ManualPurposeBundleRetriesOffsetAdjuster(weight=1.68), RoundingManualPurposeBundleAdjuster(step=0.1), TieredManualPurposeBundleAdjuster(bounds=[5357.0, 7895.0], rates=[0.88, 1.12]), RegionManualPurposeBundleAdjuster(factors={"south": 1.27, "retail": 0.95, "west": 1.06}), FlaggedManualPurposeBundleAdjuster(flags=flags, flag="manual-purpose-bundle-batched", percent=-1.3), PercentManualPurposeBundleAdjuster(percent=2.9)],
        trace=[],
        floor=3.0,
        ceiling=11028.3,
    )


def probe_manual_purpose_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-purpose-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def manual_purpose_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def manual_purpose_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 75004.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 75004.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_manual_purpose_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
