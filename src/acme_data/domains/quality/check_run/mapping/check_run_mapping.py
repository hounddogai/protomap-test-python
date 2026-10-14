"""Check run mappings: the record, its stores, calculation, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.tiered_run_checkpoint.default_check_run_notice import DefaultCheckRunNotice
from acme_data.domains.quality.check_run.tiered_run_checkpoint.tiered_check_run_checkpoint import (
    normalize_tiered_check_run_checkpoint_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CheckRunMappingStatus(StrEnum):
    """Where a check run mapping is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CheckRunMapping:
    """The record of a check run mapping and its current status."""

    code: str
    title: str
    bytes_scanned: int
    checksum: str
    score: float
    weight: float
    batch_size: int
    expires_at: int
    status: CheckRunMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunMappingStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CheckRunMappingStatus) -> bool:
        match self.status:
            case CheckRunMappingStatus.CREATED:
                return next_ == CheckRunMappingStatus.PUBLISHED
            case CheckRunMappingStatus.VALIDATED:
                return next_ == CheckRunMappingStatus.PUBLISHED or next_ == CheckRunMappingStatus.RETIRED
            case CheckRunMappingStatus.PUBLISHED:
                return next_ == CheckRunMappingStatus.RETIRED
        return False

    def move_to(self, next_: CheckRunMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'check run mapping'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.bytes_scanned) - float(self.batch_size), 2)

    def copy(self) -> CheckRunMapping:
        return CheckRunMapping(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            checksum=self.checksum,
            score=self.score,
            weight=self.weight,
            batch_size=self.batch_size,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_check_run_mapping(code: str, title: str) -> CheckRunMapping:
    """Starts a check run mapping in status created."""
    return CheckRunMapping(
        code=code,
        title=title,
        bytes_scanned=0,
        checksum="",
        score=0.0,
        weight=0.0,
        batch_size=0,
        expires_at=0,
        status=CheckRunMappingStatus.CREATED,
    )


class CheckRunMappingStore(Protocol):
    """Keeps check run mappings by code."""

    def find(self, code: str) -> CheckRunMapping | None: ...

    def save(self, item: CheckRunMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CheckRunMapping]: ...


@dataclass
class MemoryCheckRunMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CheckRunMapping]
    order: list[str]

    def find(self, code: str) -> CheckRunMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CheckRunMapping) -> None:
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

    def list(self) -> list[CheckRunMapping]:
        out: list[CheckRunMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_check_run_mapping_store() -> CheckRunMappingStore:
    return MemoryCheckRunMappingStore(items={}, order=[])


@dataclass
class CachedCheckRunMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCheckRunMappingStore
    entries: dict[str, CheckRunMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CheckRunMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CheckRunMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CheckRunMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CheckRunMapping]:
        return self.inner.list()


def new_cached_check_run_mapping_store(
    inner: MemoryCheckRunMappingStore,
    ttl: int,
    clock: Clock,
) -> CheckRunMappingStore:
    return CachedCheckRunMappingStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CheckRunMappingQuery:
    """Selects check run mappings. Empty fields match all."""

    title: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: CheckRunMapping) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CheckRunMapping]) -> list[CheckRunMapping]:
        matched: list[CheckRunMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_check_run_mappings(store: CheckRunMappingStore, query: CheckRunMappingQuery) -> list[CheckRunMapping]:
    return query.apply(store.list())


class CheckRunMappingModifier(Protocol):
    """One step of the check run mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CheckRunMapping, value: float) -> float: ...


@dataclass
class TieredCheckRunMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CheckRunMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapCheckRunMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CheckRunMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CheckRunMappingWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: CheckRunMapping, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class PercentCheckRunMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CheckRunMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CheckRunMappingEngine:
    """Runs the check run mapping steps in order and keeps a trace of each."""

    steps: list[CheckRunMappingModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CheckRunMapping) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[CheckRunMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_check_run_mapping_engine() -> CheckRunMappingEngine:
    return CheckRunMappingEngine(
        steps=[TieredCheckRunMappingAdjuster(bounds=[2296.0, 3357.0, 5463.0], rates=[0.9, 1.04, 1.03]), CapCheckRunMappingAdjuster(cap=18877.0), CheckRunMappingWeightOffsetAdjuster(weight=0.82), PercentCheckRunMappingAdjuster(percent=-24.6)],
        trace=[],
        floor=2.8,
        ceiling=24584.3,
    )


def classify_check_run_mapping(score: float) -> str:
    """Names the band a check run mapping score falls in."""
    if score < 37.2:
        return "minimal"
    if score < 82.7:
        return "watch"
    return "ok"


def probe_check_run_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("check-run-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def check_run_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def check_run_mapping_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_default_check_run_notices_for_mapping(items: list[DefaultCheckRunNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_check_run_mappings_from_notice(items: list[DefaultCheckRunNotice]) -> list[CheckRunMapping]:
    out: list[CheckRunMapping] = []
    for item in items:
        derived = new_check_run_mapping(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def classify_check_run_mapping_extra(item: CheckRunMapping) -> str:
    return normalize_tiered_check_run_checkpoint_code(item.code)
