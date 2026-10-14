"""Sync run digests: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class SyncRunDigestStatus(StrEnum):
    """Where a sync run digest is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SyncRunDigest:
    """The record of a sync run digest and its current status."""

    code: str
    name: str
    row_count: int
    locale: str
    sample_rate: float
    title: str
    sequence: int
    partition: str
    rate: float
    status: SyncRunDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunDigestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SyncRunDigestStatus) -> bool:
        match self.status:
            case SyncRunDigestStatus.PROPOSED:
                return next_ == SyncRunDigestStatus.APPROVED
            case SyncRunDigestStatus.APPROVED:
                return next_ == SyncRunDigestStatus.WITHDRAWN
            case SyncRunDigestStatus.REJECTED:
                return next_ == SyncRunDigestStatus.WITHDRAWN
        return False

    def move_to(self, next_: SyncRunDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_load(self) -> float:
        return round(float(self.row_count) + self.sample_rate, 2)

    def copy(self) -> SyncRunDigest:
        return SyncRunDigest(
            code=self.code,
            name=self.name,
            row_count=self.row_count,
            locale=self.locale,
            sample_rate=self.sample_rate,
            title=self.title,
            sequence=self.sequence,
            partition=self.partition,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_sync_run_digest(code: str, name: str) -> SyncRunDigest:
    """Starts a sync run digest in status proposed."""
    return SyncRunDigest(
        code=code,
        name=name,
        row_count=0,
        locale="",
        sample_rate=0.0,
        title="",
        sequence=0,
        partition="",
        rate=0.0,
        status=SyncRunDigestStatus.PROPOSED,
    )


class SyncRunDigestRule(Protocol):
    """A rule a sync run digest must pass. Check returns its problems, or none."""

    def check(self, item: SyncRunDigest) -> list[str]: ...


@dataclass
class SyncRunDigestSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: SyncRunDigest) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class SyncRunDigestRequiredLocaleRule:
    message: str

    def check(self, item: SyncRunDigest) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunDigestRowCountRangeRule:
    min: int
    max: int

    def check(self, item: SyncRunDigest) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SyncRunDigestValidator:
    """Runs every rule of a sync run digest."""

    rules: list[SyncRunDigestRule]

    def validate(self, item: SyncRunDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SyncRunDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SyncRunDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_sync_run_digest_validator() -> SyncRunDigestValidator:
    return SyncRunDigestValidator(
        rules=[SyncRunDigestSampleRateRangeRule(min=7.7, max=2054.7), SyncRunDigestRequiredLocaleRule(message="sync run digest needs a value"), SyncRunDigestRowCountRangeRule(min=255, max=1000)],
    )


class SyncRunDigestStore(Protocol):
    """Keeps sync run digests by code."""

    def find(self, code: str) -> SyncRunDigest | None: ...

    def save(self, item: SyncRunDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SyncRunDigest]: ...


@dataclass
class MemorySyncRunDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SyncRunDigest]
    order: list[str]

    def find(self, code: str) -> SyncRunDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SyncRunDigest) -> None:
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

    def list(self) -> list[SyncRunDigest]:
        out: list[SyncRunDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_sync_run_digest_store() -> SyncRunDigestStore:
    return MemorySyncRunDigestStore(items={}, order=[])


@dataclass
class CachedSyncRunDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySyncRunDigestStore
    entries: dict[str, SyncRunDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SyncRunDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SyncRunDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SyncRunDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SyncRunDigest]:
        return self.inner.list()


def new_cached_sync_run_digest_store(inner: MemorySyncRunDigestStore, ttl: int, clock: Clock) -> SyncRunDigestStore:
    return CachedSyncRunDigestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SyncRunDigestQuery:
    """Selects sync run digests. Empty fields match all."""

    locale: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: SyncRunDigest) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SyncRunDigest]) -> list[SyncRunDigest]:
        matched: list[SyncRunDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_sync_run_digests(store: SyncRunDigestStore, query: SyncRunDigestQuery) -> list[SyncRunDigest]:
    return query.apply(store.list())


class SyncRunDigestAdjuster(Protocol):
    """One step of the sync run digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SyncRunDigest, value: float) -> float: ...


@dataclass
class LocaleSyncRunDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: SyncRunDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SyncRunDigestSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: SyncRunDigest, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class RoundingSyncRunDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SyncRunDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredSyncRunDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SyncRunDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumSyncRunDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SyncRunDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentSyncRunDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SyncRunDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SyncRunDigestEngine:
    """Runs the sync run digest steps in order and keeps a trace of each."""

    steps: list[SyncRunDigestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SyncRunDigest) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SyncRunDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_sync_run_digest_engine() -> SyncRunDigestEngine:
    return SyncRunDigestEngine(
        steps=[LocaleSyncRunDigestAdjuster(factors={"central": 0.91}), SyncRunDigestSampleRateOffsetAdjuster(weight=0.15), RoundingSyncRunDigestAdjuster(step=0.1), TieredSyncRunDigestAdjuster(bounds=[1411.0, 2149.0, 5722.0, 6104.0], rates=[1.07, 0.84, 1.16, 1.0]), MinimumSyncRunDigestAdjuster(minimum=44.9), PercentSyncRunDigestAdjuster(percent=-16.9)],
        trace=[],
        floor=3.5,
        ceiling=95161.8,
    )


def classify_sync_run_digest(score: float) -> str:
    """Names the band a sync run digest score falls in."""
    if score < 41.0:
        return "elevated"
    if score < 52.9:
        return "watch"
    if score < 78.7:
        return "ok"
    return "high"


def merge_sync_run_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
