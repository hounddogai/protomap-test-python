"""Legacy topic targets: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyTopicTargetStatus(StrEnum):
    """Where a legacy topic target is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyTopicTarget:
    """A legacy topic target as the topic team keeps it."""

    code: str
    title: str
    threshold: float
    model_id: str
    channel: str
    updated_at: int
    timezone: str
    active: bool
    budget: float
    status: LegacyTopicTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyTopicTargetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyTopicTargetStatus) -> bool:
        match self.status:
            case LegacyTopicTargetStatus.DRAFT:
                return next_ == LegacyTopicTargetStatus.SUSPENDED
            case LegacyTopicTargetStatus.PENDING:
                match next_:
                    case LegacyTopicTargetStatus.SUSPENDED:
                        return True
                return False
            case LegacyTopicTargetStatus.ACTIVE:
                match next_:
                    case LegacyTopicTargetStatus.SUSPENDED | LegacyTopicTargetStatus.CLOSED:
                        return True
                return False
            case LegacyTopicTargetStatus.SUSPENDED:
                match next_:
                    case LegacyTopicTargetStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyTopicTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy topic target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_exposure(self) -> float:
        return round(self.budget + float(self.updated_at), 2)

    def copy(self) -> LegacyTopicTarget:
        return LegacyTopicTarget(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            model_id=self.model_id,
            channel=self.channel,
            updated_at=self.updated_at,
            timezone=self.timezone,
            active=self.active,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_legacy_topic_target(code: str, title: str) -> LegacyTopicTarget:
    """Starts a legacy topic target in status draft."""
    return LegacyTopicTarget(
        code=code,
        title=title,
        threshold=0.0,
        model_id="",
        channel="",
        updated_at=0,
        timezone="",
        active=False,
        budget=0.0,
        status=LegacyTopicTargetStatus.DRAFT,
    )


class LegacyTopicTargetStore(Protocol):
    """Keeps legacy topic targets by code."""

    def find(self, code: str) -> LegacyTopicTarget | None: ...

    def save(self, item: LegacyTopicTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyTopicTarget]: ...


@dataclass
class MemoryLegacyTopicTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyTopicTarget]
    order: list[str]

    def find(self, code: str) -> LegacyTopicTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyTopicTarget) -> None:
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

    def list(self) -> list[LegacyTopicTarget]:
        out: list[LegacyTopicTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_topic_target_store() -> LegacyTopicTargetStore:
    return MemoryLegacyTopicTargetStore(items={}, order=[])


@dataclass
class CachedLegacyTopicTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyTopicTargetStore
    entries: dict[str, LegacyTopicTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyTopicTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyTopicTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyTopicTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyTopicTarget]:
        return self.inner.list()


def new_cached_legacy_topic_target_store(
    inner: MemoryLegacyTopicTargetStore,
    ttl: int,
    clock: Clock,
) -> LegacyTopicTargetStore:
    return CachedLegacyTopicTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class LegacyTopicTargetQuery:
    """Selects legacy topic targets. Empty fields match all."""

    channel: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyTopicTarget) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyTopicTarget]) -> list[LegacyTopicTarget]:
        matched: list[LegacyTopicTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_topic_targets(
    store: LegacyTopicTargetStore,
    query: LegacyTopicTargetQuery,
) -> list[LegacyTopicTarget]:
    return query.apply(store.list())


class LegacyTopicTargetStep(Protocol):
    """One step of the legacy topic target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyTopicTarget, value: float) -> float: ...


@dataclass
class FlaggedLegacyTopicTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyTopicTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLegacyTopicTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyTopicTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumLegacyTopicTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyTopicTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapLegacyTopicTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyTopicTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingLegacyTopicTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyTopicTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyTopicTargetEngine:
    """Runs the legacy topic target steps in order and keeps a trace of each."""

    steps: list[LegacyTopicTargetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LegacyTopicTarget) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[LegacyTopicTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_legacy_topic_target_engine(flags: Registry) -> LegacyTopicTargetEngine:
    return LegacyTopicTargetEngine(
        steps=[FlaggedLegacyTopicTargetAdjuster(flags=flags, flag="legacy-topic-target-tiered", percent=0.6), TieredLegacyTopicTargetAdjuster(bounds=[4484.0, 7627.0, 8408.0, 9147.0], rates=[0.98, 1.2, 0.92, 0.85]), MinimumLegacyTopicTargetAdjuster(minimum=25.9), CapLegacyTopicTargetAdjuster(cap=35003.0), RoundingLegacyTopicTargetAdjuster(step=1.0)],
        trace=[],
        floor=0.7,
        ceiling=98780.2,
    )


@dataclass
class LegacyTopicTargetReport:
    """Totals of legacy topic targets by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_legacy_topic_target_report(
    title: str,
    items: list[LegacyTopicTarget],
    clock: Clock,
) -> LegacyTopicTargetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return LegacyTopicTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_legacy_topic_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-topic-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_legacy_topic_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_topic_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 9866.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 9866.0:
            break
        spent += amount
        accepted += 1
    return accepted


def legacy_topic_target_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
