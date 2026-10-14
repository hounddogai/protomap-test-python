"""Sync run manifests: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.sync_run.run_claim.capped_sync_run_claim import capped_sync_run_claim_weight
from acme_data.domains.ingestion.sync_run.run_claim.rolling_sync_run_cycle import RollingSyncRunCycle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class SyncRunManifestStatus(StrEnum):
    """Where a sync run manifest is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SyncRunManifest:
    """One sync run manifest, with what the planners need to act on it."""

    code: str
    title: str
    threshold: float
    drift: float
    source: str
    status: SyncRunManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunManifestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SyncRunManifestStatus) -> bool:
        match self.status:
            case SyncRunManifestStatus.OPEN:
                return next_ == SyncRunManifestStatus.IN_REVIEW or next_ == SyncRunManifestStatus.REOPENED
            case SyncRunManifestStatus.IN_REVIEW:
                match next_:
                    case SyncRunManifestStatus.REOPENED | SyncRunManifestStatus.ARCHIVED:
                        return True
                return False
            case SyncRunManifestStatus.RESOLVED:
                return next_ == SyncRunManifestStatus.REOPENED
            case SyncRunManifestStatus.REOPENED:
                match next_:
                    case SyncRunManifestStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: SyncRunManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_volume(self) -> float:
        return round(self.threshold + self.drift, 2)

    def copy(self) -> SyncRunManifest:
        return SyncRunManifest(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            drift=self.drift,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_sync_run_manifest(code: str, title: str) -> SyncRunManifest:
    """Starts a sync run manifest in status open."""
    return SyncRunManifest(
        code=code,
        title=title,
        threshold=0.0,
        drift=0.0,
        source="",
        status=SyncRunManifestStatus.OPEN,
    )


class SyncRunManifestRule(Protocol):
    """A rule a sync run manifest must pass. Check returns its problems, or none."""

    def check(self, item: SyncRunManifest) -> list[str]: ...


@dataclass
class SyncRunManifestCodeLengthRule:
    max_length: int

    def check(self, item: SyncRunManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunManifestRequiredTitleRule:
    message: str

    def check(self, item: SyncRunManifest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunManifestRequiredSourceRule:
    message: str

    def check(self, item: SyncRunManifest) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunManifestThresholdRangeRule:
    min: float
    max: float

    def check(self, item: SyncRunManifest) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class SyncRunManifestAllowedCodeRule:
    allowed: list[str]

    def check(self, item: SyncRunManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class SyncRunManifestRequiredCodeRule:
    message: str

    def check(self, item: SyncRunManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunManifestValidator:
    """Runs every rule of a sync run manifest."""

    rules: list[SyncRunManifestRule]

    def validate(self, item: SyncRunManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SyncRunManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SyncRunManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_sync_run_manifest_validator() -> SyncRunManifestValidator:
    return SyncRunManifestValidator(
        rules=[SyncRunManifestCodeLengthRule(max_length=1000), SyncRunManifestRequiredTitleRule(message="sync run manifest needs this field"), SyncRunManifestRequiredSourceRule(message="sync run manifest needs a value"), SyncRunManifestThresholdRangeRule(min=7.2, max=2837.2), SyncRunManifestAllowedCodeRule(allowed=["regional"]), SyncRunManifestRequiredCodeRule(message="sync run manifest needs a value")],
    )


class SyncRunManifestStore(Protocol):
    """Keeps sync run manifests by code."""

    def find(self, code: str) -> SyncRunManifest | None: ...

    def save(self, item: SyncRunManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SyncRunManifest]: ...


@dataclass
class MemorySyncRunManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SyncRunManifest]
    order: list[str]

    def find(self, code: str) -> SyncRunManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SyncRunManifest) -> None:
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

    def list(self) -> list[SyncRunManifest]:
        out: list[SyncRunManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_sync_run_manifest_store() -> SyncRunManifestStore:
    return MemorySyncRunManifestStore(items={}, order=[])


@dataclass
class CachedSyncRunManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySyncRunManifestStore
    entries: dict[str, SyncRunManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SyncRunManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SyncRunManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SyncRunManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SyncRunManifest]:
        return self.inner.list()


def new_cached_sync_run_manifest_store(
    inner: MemorySyncRunManifestStore,
    ttl: int,
    clock: Clock,
) -> SyncRunManifestStore:
    return CachedSyncRunManifestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SyncRunManifestQuery:
    """Selects sync run manifests. Empty fields match all."""

    source: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: SyncRunManifest) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SyncRunManifest]) -> list[SyncRunManifest]:
        matched: list[SyncRunManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_sync_run_manifests(store: SyncRunManifestStore, query: SyncRunManifestQuery) -> list[SyncRunManifest]:
    return query.apply(store.list())


class SyncRunManifestFactor(Protocol):
    """One step of the sync run manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SyncRunManifest, value: float) -> float: ...


@dataclass
class SyncRunManifestThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: SyncRunManifest, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class PercentSyncRunManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SyncRunManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapSyncRunManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SyncRunManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SourceSyncRunManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: SyncRunManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingSyncRunManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SyncRunManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SyncRunManifestEngine:
    """Runs the sync run manifest steps in order and keeps a trace of each."""

    steps: list[SyncRunManifestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SyncRunManifest) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SyncRunManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_sync_run_manifest_engine() -> SyncRunManifestEngine:
    return SyncRunManifestEngine(
        steps=[SyncRunManifestThresholdOffsetAdjuster(weight=0.76), PercentSyncRunManifestAdjuster(percent=-19.7), CapSyncRunManifestAdjuster(cap=874.0), SourceSyncRunManifestAdjuster(factors={"online": 0.81, "west": 1.39}), RoundingSyncRunManifestAdjuster(step=0.05)],
        trace=[],
        floor=0.7,
        ceiling=36219.6,
    )


@dataclass
class SyncRunManifestDesk:
    """Moves sync run manifests through their life cycle and keeps a journal of what it did."""

    store: SyncRunManifestStore
    validator: SyncRunManifestValidator
    clock: Clock
    journal: list[str]
    engine: SyncRunManifestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(SyncRunManifestStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SyncRunManifestStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run manifest {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_sync_run_manifest_desk(store: SyncRunManifestStore, clock: Clock) -> SyncRunManifestDesk:
    return SyncRunManifestDesk(
        store=store,
        validator=default_sync_run_manifest_validator(),
        clock=clock,
        journal=[],
        engine=default_sync_run_manifest_engine(),
    )


def sync_run_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def classify_sync_run_manifest(score: float) -> str:
    """Names the band a sync run manifest score falls in."""
    if score < 11.5:
        return "elevated"
    if score < 42.4:
        return "high"
    if score < 45.8:
        return "minimal"
    if score < 50.0:
        return "critical"
    return "watch"


def summarize_rolling_sync_run_cycles_for_manifest(items: list[RollingSyncRunCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_sync_run_manifests_from_cycle(items: list[RollingSyncRunCycle]) -> list[SyncRunManifest]:
    out: list[SyncRunManifest] = []
    for item in items:
        derived = new_sync_run_manifest(item.code + "-copy", item.label())
        out.append(derived)
    return out


def classify_sync_run_manifest_extra(item: SyncRunManifest) -> float:
    return capped_sync_run_claim_weight(1, True)
