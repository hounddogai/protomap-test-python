"""Strict warehouse credit rollups: the record, its stores, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.schedule.pending_query_cost_score import (
    PendingQueryCostScore,
    pending_query_cost_score_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class StrictWarehouseCreditRollupStatus(StrEnum):
    """Where a strict warehouse credit rollup is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class StrictWarehouseCreditRollup:
    """A strict warehouse credit rollup as the warehouse credit team keeps it."""

    code: str
    label: str
    summary: str
    duration_minutes: int
    rate: float
    schema_version: int
    channel: str
    attributes: dict[str, str]
    timezone: str
    expires_at: int
    status: StrictWarehouseCreditRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictWarehouseCreditRollupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: StrictWarehouseCreditRollupStatus) -> bool:
        match self.status:
            case StrictWarehouseCreditRollupStatus.REQUESTED:
                match next_:
                    case StrictWarehouseCreditRollupStatus.EXPIRED:
                        return True
                return False
            case StrictWarehouseCreditRollupStatus.GRANTED:
                match next_:
                    case StrictWarehouseCreditRollupStatus.REVOKED | StrictWarehouseCreditRollupStatus.EXPIRED:
                        return True
                return False
            case StrictWarehouseCreditRollupStatus.REVOKED:
                match next_:
                    case StrictWarehouseCreditRollupStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictWarehouseCreditRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict warehouse credit rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_volume(self) -> float:
        return round(self.rate - float(self.expires_at), 2)

    def copy(self) -> StrictWarehouseCreditRollup:
        return StrictWarehouseCreditRollup(
            code=self.code,
            label=self.label,
            summary=self.summary,
            duration_minutes=self.duration_minutes,
            rate=self.rate,
            schema_version=self.schema_version,
            channel=self.channel,
            attributes=self.attributes,
            timezone=self.timezone,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_strict_warehouse_credit_rollup(code: str, label: str) -> StrictWarehouseCreditRollup:
    """Starts a strict warehouse credit rollup in status requested."""
    return StrictWarehouseCreditRollup(
        code=code,
        label=label,
        summary="",
        duration_minutes=0,
        rate=0.0,
        schema_version=0,
        channel="",
        attributes={},
        timezone="",
        expires_at=0,
        status=StrictWarehouseCreditRollupStatus.REQUESTED,
    )


class StrictWarehouseCreditRollupStore(Protocol):
    """Keeps strict warehouse credit rollups by code."""

    def find(self, code: str) -> StrictWarehouseCreditRollup | None: ...

    def save(self, item: StrictWarehouseCreditRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictWarehouseCreditRollup]: ...


@dataclass
class MemoryStrictWarehouseCreditRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictWarehouseCreditRollup]
    order: list[str]

    def find(self, code: str) -> StrictWarehouseCreditRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictWarehouseCreditRollup) -> None:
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

    def list(self) -> list[StrictWarehouseCreditRollup]:
        out: list[StrictWarehouseCreditRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_warehouse_credit_rollup_store() -> StrictWarehouseCreditRollupStore:
    return MemoryStrictWarehouseCreditRollupStore(items={}, order=[])


@dataclass
class CachedStrictWarehouseCreditRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictWarehouseCreditRollupStore
    entries: dict[str, StrictWarehouseCreditRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictWarehouseCreditRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictWarehouseCreditRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictWarehouseCreditRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictWarehouseCreditRollup]:
        return self.inner.list()


def new_cached_strict_warehouse_credit_rollup_store(
    inner: MemoryStrictWarehouseCreditRollupStore,
    ttl: int,
    clock: Clock,
) -> StrictWarehouseCreditRollupStore:
    return CachedStrictWarehouseCreditRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictWarehouseCreditRollupQuery:
    """Selects strict warehouse credit rollups. Empty fields match all."""

    channel: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictWarehouseCreditRollup) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictWarehouseCreditRollup]) -> list[StrictWarehouseCreditRollup]:
        matched: list[StrictWarehouseCreditRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_warehouse_credit_rollups(
    store: StrictWarehouseCreditRollupStore,
    query: StrictWarehouseCreditRollupQuery,
) -> list[StrictWarehouseCreditRollup]:
    return query.apply(store.list())


class StrictWarehouseCreditRollupFactor(Protocol):
    """One step of the strict warehouse credit rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictWarehouseCreditRollup, value: float) -> float: ...


@dataclass
class FlaggedStrictWarehouseCreditRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictWarehouseCreditRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumStrictWarehouseCreditRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictWarehouseCreditRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingStrictWarehouseCreditRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictWarehouseCreditRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ChannelStrictWarehouseCreditRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: StrictWarehouseCreditRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StrictWarehouseCreditRollupSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: StrictWarehouseCreditRollup, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class TieredStrictWarehouseCreditRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictWarehouseCreditRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StrictWarehouseCreditRollupEngine:
    """Runs the strict warehouse credit rollup steps in order and keeps a trace of each."""

    steps: list[StrictWarehouseCreditRollupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StrictWarehouseCreditRollup) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[StrictWarehouseCreditRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_strict_warehouse_credit_rollup_engine(flags: Registry) -> StrictWarehouseCreditRollupEngine:
    return StrictWarehouseCreditRollupEngine(
        steps=[FlaggedStrictWarehouseCreditRollupAdjuster(flags=flags, flag="strict-warehouse-credit-rollup-strict", percent=-3.5), MinimumStrictWarehouseCreditRollupAdjuster(minimum=49.6), RoundingStrictWarehouseCreditRollupAdjuster(step=0.1), ChannelStrictWarehouseCreditRollupAdjuster(factors={"central": 1.3, "south": 0.92}), StrictWarehouseCreditRollupSchemaVersionOffsetAdjuster(weight=1.81), TieredStrictWarehouseCreditRollupAdjuster(bounds=[851.0, 2598.0, 3693.0, 9220.0], rates=[1.14, 1.04, 1.04, 0.82])],
        trace=[],
        floor=1.9,
        ceiling=24353.5,
    )


@dataclass
class StrictWarehouseCreditRollupView:
    """How screens and exports show a strict warehouse credit rollup."""

    code: str
    label: str
    summary: str
    duration_minutes: str
    rate: str
    schema_version: str
    channel_text: str
    timezone: str
    expires_at_text: str
    status_label: str


def to_strict_warehouse_credit_rollup_view(item: StrictWarehouseCreditRollup) -> StrictWarehouseCreditRollupView:
    return StrictWarehouseCreditRollupView(
        code=item.code,
        label=item.label,
        summary=item.summary,
        duration_minutes=str(item.duration_minutes),
        rate=format(item.rate, ".2f"),
        schema_version=str(item.schema_version),
        channel_text=item.channel,
        timezone=truncate(item.timezone, 40),
        expires_at_text=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_strict_warehouse_credit_rollup_views(
    items: list[StrictWarehouseCreditRollup],
) -> list[StrictWarehouseCreditRollupView]:
    views: list[StrictWarehouseCreditRollupView] = []
    for item in items:
        views.append(to_strict_warehouse_credit_rollup_view(item))
    return views


def sum_strict_warehouse_credit_rollup_view(view: StrictWarehouseCreditRollupView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_rate = float(view.rate)
    parsed_schema_version = int(view.schema_version)
    return float(parsed_duration_minutes) + parsed_rate + float(parsed_schema_version)


def normalize_strict_warehouse_credit_rollup_code(code: str) -> str:
    """Puts a strict warehouse credit rollup code in its canonical SWCR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SWCR-"):
        return clean
    return f"SWCR-{clean.replace(' ', '-')}"


def strict_warehouse_credit_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def strict_warehouse_credit_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.53
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_pending_query_cost_scores_for_rollup(items: list[PendingQueryCostScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_strict_warehouse_credit_rollups_from_score(
    items: list[PendingQueryCostScore],
) -> list[StrictWarehouseCreditRollup]:
    out: list[StrictWarehouseCreditRollup] = []
    for item in items:
        derived = new_strict_warehouse_credit_rollup(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def resolve_strict_warehouse_credit_rollup(item: StrictWarehouseCreditRollup) -> float:
    return pending_query_cost_score_weight(1, True)
