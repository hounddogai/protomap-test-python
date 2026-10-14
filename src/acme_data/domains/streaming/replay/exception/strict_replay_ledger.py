"""Strict replay ledgers: the record, its stores, calculation, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.override_item.partition_plan_checkpoint import (
    PartitionPlanCheckpoint,
)
from acme_data.domains.streaming.partition_plan.override_item.partition_plan_policy import (
    classify_partition_plan_policy,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class StrictReplayLedgerStatus(StrEnum):
    """Where a strict replay ledger is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class StrictReplayLedger:
    """A strict replay ledger as the replay team keeps it."""

    code: str
    label: str
    feature_name: str
    null_ratio: float
    country: str
    maximum: float
    partition: str
    timezone: str
    batch_size: int
    status: StrictReplayLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictReplayLedgerStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: StrictReplayLedgerStatus) -> bool:
        match self.status:
            case StrictReplayLedgerStatus.PROPOSED:
                return next_ == StrictReplayLedgerStatus.APPROVED or next_ == StrictReplayLedgerStatus.WITHDRAWN
            case StrictReplayLedgerStatus.APPROVED:
                return next_ == StrictReplayLedgerStatus.WITHDRAWN
            case StrictReplayLedgerStatus.REJECTED:
                match next_:
                    case StrictReplayLedgerStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: StrictReplayLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict replay ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'strict replay ledger'} {self.code}"

    def projected_exposure(self) -> float:
        return round(self.maximum * float(self.batch_size), 2)

    def copy(self) -> StrictReplayLedger:
        return StrictReplayLedger(
            code=self.code,
            label=self.label,
            feature_name=self.feature_name,
            null_ratio=self.null_ratio,
            country=self.country,
            maximum=self.maximum,
            partition=self.partition,
            timezone=self.timezone,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_strict_replay_ledger(code: str, label: str) -> StrictReplayLedger:
    """Starts a strict replay ledger in status proposed."""
    return StrictReplayLedger(
        code=code,
        label=label,
        feature_name="",
        null_ratio=0.0,
        country="",
        maximum=0.0,
        partition="",
        timezone="",
        batch_size=0,
        status=StrictReplayLedgerStatus.PROPOSED,
    )


class StrictReplayLedgerStore(Protocol):
    """Keeps strict replay ledgers by code."""

    def find(self, code: str) -> StrictReplayLedger | None: ...

    def save(self, item: StrictReplayLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictReplayLedger]: ...


@dataclass
class MemoryStrictReplayLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictReplayLedger]
    order: list[str]

    def find(self, code: str) -> StrictReplayLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictReplayLedger) -> None:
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

    def list(self) -> list[StrictReplayLedger]:
        out: list[StrictReplayLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_replay_ledger_store() -> StrictReplayLedgerStore:
    return MemoryStrictReplayLedgerStore(items={}, order=[])


@dataclass
class CachedStrictReplayLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictReplayLedgerStore
    entries: dict[str, StrictReplayLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictReplayLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictReplayLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictReplayLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictReplayLedger]:
        return self.inner.list()


def new_cached_strict_replay_ledger_store(
    inner: MemoryStrictReplayLedgerStore,
    ttl: int,
    clock: Clock,
) -> StrictReplayLedgerStore:
    return CachedStrictReplayLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictReplayLedgerQuery:
    """Selects strict replay ledgers. Empty fields match all."""

    country: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictReplayLedger) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictReplayLedger]) -> list[StrictReplayLedger]:
        matched: list[StrictReplayLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_replay_ledgers(
    store: StrictReplayLedgerStore,
    query: StrictReplayLedgerQuery,
) -> list[StrictReplayLedger]:
    return query.apply(store.list())


class StrictReplayLedgerModifier(Protocol):
    """One step of the strict replay ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictReplayLedger, value: float) -> float: ...


@dataclass
class PercentStrictReplayLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictReplayLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryStrictReplayLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: StrictReplayLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StrictReplayLedgerMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: StrictReplayLedger, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class StrictReplayLedgerEngine:
    """Runs the strict replay ledger steps in order and keeps a trace of each."""

    steps: list[StrictReplayLedgerModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictReplayLedger) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[StrictReplayLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_replay_ledger_engine() -> StrictReplayLedgerEngine:
    return StrictReplayLedgerEngine(
        steps=[PercentStrictReplayLedgerAdjuster(percent=-11.1), CountryStrictReplayLedgerAdjuster(factors={"south": 1.0, "north": 1.36}), StrictReplayLedgerMaximumOffsetAdjuster(weight=1.6)],
        trace=[],
        floor=0.2,
        ceiling=83870.9,
    )


@dataclass
class StrictReplayLedgerView:
    """How screens and exports show a strict replay ledger."""

    code: str
    label: str
    feature_name_text: str
    null_ratio: str
    country: str
    maximum: str
    partition: str
    timezone: str
    batch_size_text: str
    status_label: str


def to_strict_replay_ledger_view(item: StrictReplayLedger) -> StrictReplayLedgerView:
    return StrictReplayLedgerView(
        code=item.code,
        label=item.label,
        feature_name_text=truncate(item.feature_name, 80),
        null_ratio=format(item.null_ratio, ".2f"),
        country=truncate(item.country, 64),
        maximum=format(item.maximum, ".2f"),
        partition=item.partition,
        timezone=item.timezone,
        batch_size_text=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_strict_replay_ledger_views(items: list[StrictReplayLedger]) -> list[StrictReplayLedgerView]:
    views: list[StrictReplayLedgerView] = []
    for item in items:
        views.append(to_strict_replay_ledger_view(item))
    return views


def sum_strict_replay_ledger_view(view: StrictReplayLedgerView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_maximum = float(view.maximum)
    parsed_batch_size = int(view.batch_size_text)
    return parsed_null_ratio + parsed_maximum + float(parsed_batch_size)


def strict_replay_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.79
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_strict_replay_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_strict_replay_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-replay-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def strict_replay_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 57847.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 57847.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_partition_plan_checkpoints_for_ledger(items: list[PartitionPlanCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_strict_replay_ledgers_from_checkpoint(items: list[PartitionPlanCheckpoint]) -> list[StrictReplayLedger]:
    out: list[StrictReplayLedger] = []
    for item in items:
        derived = new_strict_replay_ledger(item.code + "-draft", item.label())
        out.append(derived)
    return out


def normalize_strict_replay_ledger(item: StrictReplayLedger) -> str:
    return classify_partition_plan_policy(item.projected_exposure())
