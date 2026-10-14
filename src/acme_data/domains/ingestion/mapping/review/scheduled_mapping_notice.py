"""Scheduled mapping notices: the record, its stores, calculation, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.rollup.backfill_rollup import BackfillRollup, backfill_rollup_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduledMappingNoticeStatus(StrEnum):
    """Where a scheduled mapping notice is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduledMappingNotice:
    """The record of a scheduled mapping notice and its current status."""

    code: str
    label: str
    currency: str
    cost: float
    owner_team: str
    weight: float
    score: float
    status: ScheduledMappingNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledMappingNoticeStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduledMappingNoticeStatus) -> bool:
        match self.status:
            case ScheduledMappingNoticeStatus.NEW:
                return next_ == ScheduledMappingNoticeStatus.QUEUED or next_ == ScheduledMappingNoticeStatus.DONE
            case ScheduledMappingNoticeStatus.QUEUED:
                match next_:
                    case ScheduledMappingNoticeStatus.FAILED:
                        return True
                return False
            case ScheduledMappingNoticeStatus.RUNNING:
                return next_ == ScheduledMappingNoticeStatus.DONE
            case ScheduledMappingNoticeStatus.DONE:
                match next_:
                    case ScheduledMappingNoticeStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledMappingNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled mapping notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_total(self) -> float:
        return round(self.cost * self.score, 2)

    def copy(self) -> ScheduledMappingNotice:
        return ScheduledMappingNotice(
            code=self.code,
            label=self.label,
            currency=self.currency,
            cost=self.cost,
            owner_team=self.owner_team,
            weight=self.weight,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_scheduled_mapping_notice(code: str, label: str) -> ScheduledMappingNotice:
    """Starts a scheduled mapping notice in status new."""
    return ScheduledMappingNotice(
        code=code,
        label=label,
        currency="",
        cost=0.0,
        owner_team="",
        weight=0.0,
        score=0.0,
        status=ScheduledMappingNoticeStatus.NEW,
    )


class ScheduledMappingNoticeStore(Protocol):
    """Keeps scheduled mapping notices by code."""

    def find(self, code: str) -> ScheduledMappingNotice | None: ...

    def save(self, item: ScheduledMappingNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledMappingNotice]: ...


@dataclass
class MemoryScheduledMappingNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledMappingNotice]
    order: list[str]

    def find(self, code: str) -> ScheduledMappingNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledMappingNotice) -> None:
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

    def list(self) -> list[ScheduledMappingNotice]:
        out: list[ScheduledMappingNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_mapping_notice_store() -> ScheduledMappingNoticeStore:
    return MemoryScheduledMappingNoticeStore(items={}, order=[])


@dataclass
class CachedScheduledMappingNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledMappingNoticeStore
    entries: dict[str, ScheduledMappingNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledMappingNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledMappingNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledMappingNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledMappingNotice]:
        return self.inner.list()


def new_cached_scheduled_mapping_notice_store(
    inner: MemoryScheduledMappingNoticeStore,
    ttl: int,
    clock: Clock,
) -> ScheduledMappingNoticeStore:
    return CachedScheduledMappingNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledMappingNoticeQuery:
    """Selects scheduled mapping notices. Empty fields match all."""

    owner_team: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledMappingNotice) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledMappingNotice]) -> list[ScheduledMappingNotice]:
        matched: list[ScheduledMappingNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_mapping_notices(
    store: ScheduledMappingNoticeStore,
    query: ScheduledMappingNoticeQuery,
) -> list[ScheduledMappingNotice]:
    return query.apply(store.list())


class ScheduledMappingNoticeStep(Protocol):
    """One step of the scheduled mapping notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledMappingNotice, value: float) -> float: ...


@dataclass
class ScheduledMappingNoticeWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: ScheduledMappingNotice, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class FlaggedScheduledMappingNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledMappingNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentScheduledMappingNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledMappingNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingScheduledMappingNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledMappingNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ScheduledMappingNoticeEngine:
    """Runs the scheduled mapping notice steps in order and keeps a trace of each."""

    steps: list[ScheduledMappingNoticeStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduledMappingNotice) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledMappingNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_scheduled_mapping_notice_engine(flags: Registry) -> ScheduledMappingNoticeEngine:
    return ScheduledMappingNoticeEngine(
        steps=[ScheduledMappingNoticeWeightOffsetAdjuster(weight=0.48), FlaggedScheduledMappingNoticeAdjuster(flags=flags, flag="scheduled-mapping-notice-legacy", percent=1.0), PercentScheduledMappingNoticeAdjuster(percent=-6.2), RoundingScheduledMappingNoticeAdjuster(step=0.05)],
        trace=[],
        floor=0.8,
        ceiling=92741.1,
    )


def scheduled_mapping_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.39
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_scheduled_mapping_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-mapping-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_backfill_rollups_for_notice(items: list[BackfillRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_scheduled_mapping_notices_from_rollup(items: list[BackfillRollup]) -> list[ScheduledMappingNotice]:
    out: list[ScheduledMappingNotice] = []
    for item in items:
        derived = new_scheduled_mapping_notice(item.code + "-copy", item.label())
        out.append(derived)
    return out


def settle_scheduled_mapping_notice(item: ScheduledMappingNotice) -> str:
    return backfill_rollup_bucket(item.adjusted_total())
