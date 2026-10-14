"""Legacy replay bundles: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class LegacyReplayBundleStatus(StrEnum):
    """Where a legacy replay bundle is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyReplayBundle:
    """The record of a legacy replay bundle and its current status."""

    code: str
    label: str
    amount: float
    ends_at: int
    checksum: str
    freshness_hours: int
    score: float
    reviewer: str
    region: str
    status: LegacyReplayBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyReplayBundleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyReplayBundleStatus) -> bool:
        match self.status:
            case LegacyReplayBundleStatus.DRAFT:
                return next_ == LegacyReplayBundleStatus.CLOSED
            case LegacyReplayBundleStatus.PENDING:
                match next_:
                    case LegacyReplayBundleStatus.ACTIVE:
                        return True
                return False
            case LegacyReplayBundleStatus.ACTIVE:
                return next_ == LegacyReplayBundleStatus.CLOSED
            case LegacyReplayBundleStatus.SUSPENDED:
                return next_ == LegacyReplayBundleStatus.CLOSED
        return False

    def move_to(self, next_: LegacyReplayBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy replay bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_value(self) -> float:
        return round(self.amount * self.score, 2)

    def copy(self) -> LegacyReplayBundle:
        return LegacyReplayBundle(
            code=self.code,
            label=self.label,
            amount=self.amount,
            ends_at=self.ends_at,
            checksum=self.checksum,
            freshness_hours=self.freshness_hours,
            score=self.score,
            reviewer=self.reviewer,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_legacy_replay_bundle(code: str, label: str) -> LegacyReplayBundle:
    """Starts a legacy replay bundle in status draft."""
    return LegacyReplayBundle(
        code=code,
        label=label,
        amount=0.0,
        ends_at=0,
        checksum="",
        freshness_hours=0,
        score=0.0,
        reviewer="",
        region="",
        status=LegacyReplayBundleStatus.DRAFT,
    )


class LegacyReplayBundleRule(Protocol):
    """A rule a legacy replay bundle must pass. Check returns its problems, or none."""

    def check(self, item: LegacyReplayBundle) -> list[str]: ...


@dataclass
class LegacyReplayBundleAllowedLabelRule:
    allowed: list[str]

    def check(self, item: LegacyReplayBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is below minimum"]
        return []


@dataclass
class LegacyReplayBundleRequiredCodeRule:
    message: str

    def check(self, item: LegacyReplayBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyReplayBundleCodeLengthRule:
    max_length: int

    def check(self, item: LegacyReplayBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyReplayBundleEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: LegacyReplayBundle) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyReplayBundleValidator:
    """Runs every rule of a legacy replay bundle."""

    rules: list[LegacyReplayBundleRule]

    def validate(self, item: LegacyReplayBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyReplayBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyReplayBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_replay_bundle_validator() -> LegacyReplayBundleValidator:
    return LegacyReplayBundleValidator(
        rules=[LegacyReplayBundleAllowedLabelRule(allowed=["batched", "scheduled"]), LegacyReplayBundleRequiredCodeRule(message="legacy replay bundle needs a value"), LegacyReplayBundleCodeLengthRule(max_length=80), LegacyReplayBundleEndsAtRangeRule(min=120, max=120)],
    )


class LegacyReplayBundleStore(Protocol):
    """Keeps legacy replay bundles by code."""

    def find(self, code: str) -> LegacyReplayBundle | None: ...

    def save(self, item: LegacyReplayBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyReplayBundle]: ...


@dataclass
class MemoryLegacyReplayBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyReplayBundle]
    order: list[str]

    def find(self, code: str) -> LegacyReplayBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyReplayBundle) -> None:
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

    def list(self) -> list[LegacyReplayBundle]:
        out: list[LegacyReplayBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_replay_bundle_store() -> LegacyReplayBundleStore:
    return MemoryLegacyReplayBundleStore(items={}, order=[])


@dataclass
class CachedLegacyReplayBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyReplayBundleStore
    entries: dict[str, LegacyReplayBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyReplayBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyReplayBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyReplayBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyReplayBundle]:
        return self.inner.list()


def new_cached_legacy_replay_bundle_store(
    inner: MemoryLegacyReplayBundleStore,
    ttl: int,
    clock: Clock,
) -> LegacyReplayBundleStore:
    return CachedLegacyReplayBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyReplayBundleQuery:
    """Selects legacy replay bundles. Empty fields match all."""

    region: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyReplayBundle) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyReplayBundle]) -> list[LegacyReplayBundle]:
        matched: list[LegacyReplayBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_replay_bundles(
    store: LegacyReplayBundleStore,
    query: LegacyReplayBundleQuery,
) -> list[LegacyReplayBundle]:
    return query.apply(store.list())


class LegacyReplayBundleAdjuster(Protocol):
    """One step of the legacy replay bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyReplayBundle, value: float) -> float: ...


@dataclass
class FlaggedLegacyReplayBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyReplayBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLegacyReplayBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyReplayBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentLegacyReplayBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyReplayBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionLegacyReplayBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: LegacyReplayBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredLegacyReplayBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyReplayBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LegacyReplayBundleFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: LegacyReplayBundle, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class LegacyReplayBundleEngine:
    """Runs the legacy replay bundle steps in order and keeps a trace of each."""

    steps: list[LegacyReplayBundleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LegacyReplayBundle) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyReplayBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_legacy_replay_bundle_engine(flags: Registry) -> LegacyReplayBundleEngine:
    return LegacyReplayBundleEngine(
        steps=[FlaggedLegacyReplayBundleAdjuster(flags=flags, flag="legacy-replay-bundle-default", percent=-6.2), CapLegacyReplayBundleAdjuster(cap=5770.0), PercentLegacyReplayBundleAdjuster(percent=-23.4), RegionLegacyReplayBundleAdjuster(factors={"retail": 0.99}), TieredLegacyReplayBundleAdjuster(bounds=[382.0, 4194.0, 5068.0, 6462.0], rates=[0.92, 1.13, 0.99, 0.99]), LegacyReplayBundleFreshnessHoursOffsetAdjuster(weight=1.8)],
        trace=[],
        floor=2.9,
        ceiling=94445.6,
    )


@dataclass
class LegacyReplayBundleCoordinator:
    """Moves legacy replay bundles through their life cycle and keeps a journal of what it did."""

    store: LegacyReplayBundleStore
    validator: LegacyReplayBundleValidator
    clock: Clock
    journal: list[str]
    engine: LegacyReplayBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy replay bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyReplayBundleStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy replay bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyReplayBundleStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy replay bundle {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_legacy_replay_bundle_coordinator(
    store: LegacyReplayBundleStore,
    clock: Clock,
    flags: Registry,
) -> LegacyReplayBundleCoordinator:
    return LegacyReplayBundleCoordinator(
        store=store,
        validator=default_legacy_replay_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_replay_bundle_engine(flags),
    )


def legacy_replay_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def classify_legacy_replay_bundle(score: float) -> str:
    """Names the band a legacy replay bundle score falls in."""
    if score < 3.7:
        return "ok"
    if score < 13.3:
        return "elevated"
    if score < 85.7:
        return "critical"
    return "low"
