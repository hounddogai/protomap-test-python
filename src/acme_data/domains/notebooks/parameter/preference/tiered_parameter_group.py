"""Tiered parameter groups: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class TieredParameterGroupStatus(StrEnum):
    """Where a tiered parameter group is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TieredParameterGroup:
    """A tiered parameter group. Its code is unique within a tenant."""

    code: str
    title: str
    bytes_scanned: int
    minimum: float
    accuracy: float
    expires_at: int
    drift: float
    segment: str
    status: TieredParameterGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredParameterGroupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TieredParameterGroupStatus) -> bool:
        match self.status:
            case TieredParameterGroupStatus.REQUESTED:
                match next_:
                    case TieredParameterGroupStatus.GRANTED | TieredParameterGroupStatus.REVOKED:
                        return True
                return False
            case TieredParameterGroupStatus.GRANTED:
                return next_ == TieredParameterGroupStatus.REVOKED or next_ == TieredParameterGroupStatus.EXPIRED
            case TieredParameterGroupStatus.REVOKED:
                return next_ == TieredParameterGroupStatus.EXPIRED
        return False

    def move_to(self, next_: TieredParameterGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered parameter group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'tiered parameter group'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.bytes_scanned) + float(self.expires_at), 2)

    def copy(self) -> TieredParameterGroup:
        return TieredParameterGroup(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            minimum=self.minimum,
            accuracy=self.accuracy,
            expires_at=self.expires_at,
            drift=self.drift,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_tiered_parameter_group(code: str, title: str) -> TieredParameterGroup:
    """Starts a tiered parameter group in status requested."""
    return TieredParameterGroup(
        code=code,
        title=title,
        bytes_scanned=0,
        minimum=0.0,
        accuracy=0.0,
        expires_at=0,
        drift=0.0,
        segment="",
        status=TieredParameterGroupStatus.REQUESTED,
    )


class TieredParameterGroupStore(Protocol):
    """Keeps tiered parameter groups by code."""

    def find(self, code: str) -> TieredParameterGroup | None: ...

    def save(self, item: TieredParameterGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredParameterGroup]: ...


@dataclass
class MemoryTieredParameterGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredParameterGroup]
    order: list[str]

    def find(self, code: str) -> TieredParameterGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredParameterGroup) -> None:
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

    def list(self) -> list[TieredParameterGroup]:
        out: list[TieredParameterGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_parameter_group_store() -> TieredParameterGroupStore:
    return MemoryTieredParameterGroupStore(items={}, order=[])


@dataclass
class CachedTieredParameterGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredParameterGroupStore
    entries: dict[str, TieredParameterGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredParameterGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredParameterGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredParameterGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredParameterGroup]:
        return self.inner.list()


def new_cached_tiered_parameter_group_store(
    inner: MemoryTieredParameterGroupStore,
    ttl: int,
    clock: Clock,
) -> TieredParameterGroupStore:
    return CachedTieredParameterGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredParameterGroupQuery:
    """Selects tiered parameter groups. Empty fields match all."""

    segment: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredParameterGroup) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredParameterGroup]) -> list[TieredParameterGroup]:
        matched: list[TieredParameterGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_parameter_groups(
    store: TieredParameterGroupStore,
    query: TieredParameterGroupQuery,
) -> list[TieredParameterGroup]:
    return query.apply(store.list())


class TieredParameterGroupAdjuster(Protocol):
    """One step of the tiered parameter group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredParameterGroup, value: float) -> float: ...


@dataclass
class PercentTieredParameterGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredParameterGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredParameterGroupExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: TieredParameterGroup, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class CapTieredParameterGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredParameterGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedTieredParameterGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredParameterGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumTieredParameterGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredParameterGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredParameterGroupEngine:
    """Runs the tiered parameter group steps in order and keeps a trace of each."""

    steps: list[TieredParameterGroupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredParameterGroup) -> float:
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

    def evaluate_all(self, items: list[TieredParameterGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_parameter_group_engine(flags: Registry) -> TieredParameterGroupEngine:
    return TieredParameterGroupEngine(
        steps=[PercentTieredParameterGroupAdjuster(percent=-17.8), TieredParameterGroupExpiresAtOffsetAdjuster(weight=1.56), CapTieredParameterGroupAdjuster(cap=11289.0), FlaggedTieredParameterGroupAdjuster(flags=flags, flag="tiered-parameter-group-tiered", percent=-8.6), MinimumTieredParameterGroupAdjuster(minimum=18.6)],
        trace=[],
        floor=4.0,
        ceiling=78249.0,
    )


@dataclass
class TieredParameterGroupView:
    """How screens and exports show a tiered parameter group."""

    code: str
    title: str
    bytes_scanned: str
    minimum_text: str
    accuracy: str
    expires_at: str
    drift: str
    segment_text: str
    status_label: str


def to_tiered_parameter_group_view(item: TieredParameterGroup) -> TieredParameterGroupView:
    return TieredParameterGroupView(
        code=item.code,
        title=truncate(item.title, 64),
        bytes_scanned=str(item.bytes_scanned),
        minimum_text=format(item.minimum, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        expires_at=str(item.expires_at),
        drift=format(item.drift, ".2f"),
        segment_text=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_parameter_group_views(items: list[TieredParameterGroup]) -> list[TieredParameterGroupView]:
    views: list[TieredParameterGroupView] = []
    for item in items:
        views.append(to_tiered_parameter_group_view(item))
    return views


def sum_tiered_parameter_group_view(view: TieredParameterGroupView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_minimum = float(view.minimum_text)
    parsed_accuracy = float(view.accuracy)
    return float(parsed_bytes_scanned) + parsed_minimum + parsed_accuracy


def tiered_parameter_group_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_tiered_parameter_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_tiered_parameter_group(score: float) -> str:
    """Names the band a tiered parameter group score falls in."""
    if score < 43.4:
        return "critical"
    if score < 98.9:
        return "high"
    return "elevated"


def normalize_tiered_parameter_group_code(code: str) -> str:
    """Puts a tiered parameter group code in its canonical TPG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TPG-"):
        return clean
    return f"TPG-{clean.replace(' ', '-')}"
