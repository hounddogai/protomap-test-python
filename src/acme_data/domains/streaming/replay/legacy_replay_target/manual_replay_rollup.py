"""Manual replay rollups: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.lag_digest.manual_consumer_lag_proposal import (
    ManualConsumerLagProposal,
)
from acme_data.domains.streaming.consumer_lag.lag_digest.pending_consumer_lag_slot import (
    pending_consumer_lag_slot_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class ManualReplayRollupStatus(StrEnum):
    """Where a manual replay rollup is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ManualReplayRollup:
    """A manual replay rollup. Its code is unique within a tenant."""

    code: str
    title: str
    cost: float
    updated_at: int
    attributes: dict[str, str]
    category: str
    visible: bool
    status: ManualReplayRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualReplayRollupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ManualReplayRollupStatus) -> bool:
        match self.status:
            case ManualReplayRollupStatus.PLANNED:
                return next_ == ManualReplayRollupStatus.SCHEDULED or next_ == ManualReplayRollupStatus.COMPLETED
            case ManualReplayRollupStatus.SCHEDULED:
                return next_ == ManualReplayRollupStatus.COMPLETED or next_ == ManualReplayRollupStatus.CANCELLED
            case ManualReplayRollupStatus.IN_PROGRESS:
                return next_ == ManualReplayRollupStatus.COMPLETED
            case ManualReplayRollupStatus.COMPLETED:
                match next_:
                    case ManualReplayRollupStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualReplayRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual replay rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'manual replay rollup'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_total(self) -> float:
        return round(self.cost + float(self.updated_at), 2)

    def copy(self) -> ManualReplayRollup:
        return ManualReplayRollup(
            code=self.code,
            title=self.title,
            cost=self.cost,
            updated_at=self.updated_at,
            attributes=self.attributes,
            category=self.category,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_manual_replay_rollup(code: str, title: str) -> ManualReplayRollup:
    """Starts a manual replay rollup in status planned."""
    return ManualReplayRollup(
        code=code,
        title=title,
        cost=0.0,
        updated_at=0,
        attributes={},
        category="",
        visible=False,
        status=ManualReplayRollupStatus.PLANNED,
    )


class ManualReplayRollupRule(Protocol):
    """A rule a manual replay rollup must pass. Check returns its problems, or none."""

    def check(self, item: ManualReplayRollup) -> list[str]: ...


@dataclass
class ManualReplayRollupVisibleGuardRule:
    limit: float

    def check(self, item: ManualReplayRollup) -> list[str]:
        if item.visible and item.cost > self.limit:
            return [f"cost {item.cost} exceeds {self.limit} while visible"]
        return []


@dataclass
class ManualReplayRollupCostRangeRule:
    min: float
    max: float

    def check(self, item: ManualReplayRollup) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class ManualReplayRollupCodeLengthRule:
    max_length: int

    def check(self, item: ManualReplayRollup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualReplayRollupAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ManualReplayRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is expired"]
        return []


@dataclass
class ManualReplayRollupRequiredTitleRule:
    message: str

    def check(self, item: ManualReplayRollup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualReplayRollupValidator:
    """Runs every rule of a manual replay rollup."""

    rules: list[ManualReplayRollupRule]

    def validate(self, item: ManualReplayRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualReplayRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualReplayRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_replay_rollup_validator() -> ManualReplayRollupValidator:
    return ManualReplayRollupValidator(
        rules=[ManualReplayRollupVisibleGuardRule(limit=1.6), ManualReplayRollupCostRangeRule(min=6.2, max=4344.6), ManualReplayRollupCodeLengthRule(max_length=32), ManualReplayRollupAllowedTitleRule(allowed=["global", "manual", "primary"]), ManualReplayRollupRequiredTitleRule(message="manual replay rollup needs an entry")],
    )


class ManualReplayRollupStore(Protocol):
    """Keeps manual replay rollups by code."""

    def find(self, code: str) -> ManualReplayRollup | None: ...

    def save(self, item: ManualReplayRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualReplayRollup]: ...


@dataclass
class MemoryManualReplayRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualReplayRollup]
    order: list[str]

    def find(self, code: str) -> ManualReplayRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualReplayRollup) -> None:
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

    def list(self) -> list[ManualReplayRollup]:
        out: list[ManualReplayRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_replay_rollup_store() -> ManualReplayRollupStore:
    return MemoryManualReplayRollupStore(items={}, order=[])


@dataclass
class CachedManualReplayRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualReplayRollupStore
    entries: dict[str, ManualReplayRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualReplayRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualReplayRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualReplayRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualReplayRollup]:
        return self.inner.list()


def new_cached_manual_replay_rollup_store(
    inner: MemoryManualReplayRollupStore,
    ttl: int,
    clock: Clock,
) -> ManualReplayRollupStore:
    return CachedManualReplayRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualReplayRollupQuery:
    """Selects manual replay rollups. Empty fields match all."""

    category: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualReplayRollup) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualReplayRollup]) -> list[ManualReplayRollup]:
        matched: list[ManualReplayRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_replay_rollups(
    store: ManualReplayRollupStore,
    query: ManualReplayRollupQuery,
) -> list[ManualReplayRollup]:
    return query.apply(store.list())


class ManualReplayRollupModifier(Protocol):
    """One step of the manual replay rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualReplayRollup, value: float) -> float: ...


@dataclass
class ManualReplayRollupUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: ManualReplayRollup, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class CapManualReplayRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualReplayRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentManualReplayRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualReplayRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredManualReplayRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualReplayRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumManualReplayRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualReplayRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingManualReplayRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualReplayRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualReplayRollupEngine:
    """Runs the manual replay rollup steps in order and keeps a trace of each."""

    steps: list[ManualReplayRollupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualReplayRollup) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualReplayRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_replay_rollup_engine() -> ManualReplayRollupEngine:
    return ManualReplayRollupEngine(
        steps=[ManualReplayRollupUpdatedAtOffsetAdjuster(weight=1.16), CapManualReplayRollupAdjuster(cap=1760.0), PercentManualReplayRollupAdjuster(percent=-21.3), TieredManualReplayRollupAdjuster(bounds=[3726.0, 3747.0, 4169.0, 5215.0], rates=[0.87, 1.13, 0.94, 1.09]), MinimumManualReplayRollupAdjuster(minimum=49.1), RoundingManualReplayRollupAdjuster(step=0.05)],
        trace=[],
        floor=3.5,
        ceiling=41745.9,
    )


@dataclass
class ManualReplayRollupManager:
    """Moves manual replay rollups through their life cycle and keeps a journal of what it did."""

    store: ManualReplayRollupStore
    validator: ManualReplayRollupValidator
    clock: Clock
    journal: list[str]
    engine: ManualReplayRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual replay rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualReplayRollupStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual replay rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualReplayRollupStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual replay rollup {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_manual_replay_rollup_manager(store: ManualReplayRollupStore, clock: Clock) -> ManualReplayRollupManager:
    return ManualReplayRollupManager(
        store=store,
        validator=default_manual_replay_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_replay_rollup_engine(),
    )


def merge_manual_replay_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_replay_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def summarize_manual_consumer_lag_proposals_for_rollup(items: list[ManualConsumerLagProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_manual_replay_rollups_from_proposal(items: list[ManualConsumerLagProposal]) -> list[ManualReplayRollup]:
    out: list[ManualReplayRollup] = []
    for item in items:
        derived = new_manual_replay_rollup(item.code + "-plan", item.label())
        out.append(derived)
    return out


def plan_manual_replay_rollup(item: ManualReplayRollup) -> float:
    return pending_consumer_lag_slot_weight(8, True)
