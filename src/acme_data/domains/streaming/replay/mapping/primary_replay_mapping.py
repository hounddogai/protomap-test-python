"""Primary replay mappings: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class PrimaryReplayMappingStatus(StrEnum):
    """Where a primary replay mapping is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryReplayMapping:
    """A primary replay mapping. Its code is unique within a tenant."""

    code: str
    title: str
    ceiling: float
    channel: str
    weight: float
    status: PrimaryReplayMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryReplayMappingStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryReplayMappingStatus) -> bool:
        match self.status:
            case PrimaryReplayMappingStatus.OPEN:
                return next_ == PrimaryReplayMappingStatus.IN_REVIEW or next_ == PrimaryReplayMappingStatus.REOPENED
            case PrimaryReplayMappingStatus.IN_REVIEW:
                return next_ == PrimaryReplayMappingStatus.ARCHIVED
            case PrimaryReplayMappingStatus.RESOLVED:
                match next_:
                    case PrimaryReplayMappingStatus.ARCHIVED:
                        return True
                return False
            case PrimaryReplayMappingStatus.REOPENED:
                match next_:
                    case PrimaryReplayMappingStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryReplayMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary replay mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_total(self) -> float:
        return round(self.ceiling + self.weight, 2)

    def copy(self) -> PrimaryReplayMapping:
        return PrimaryReplayMapping(
            code=self.code,
            title=self.title,
            ceiling=self.ceiling,
            channel=self.channel,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_primary_replay_mapping(code: str, title: str) -> PrimaryReplayMapping:
    """Starts a primary replay mapping in status open."""
    return PrimaryReplayMapping(
        code=code,
        title=title,
        ceiling=0.0,
        channel="",
        weight=0.0,
        status=PrimaryReplayMappingStatus.OPEN,
    )


class PrimaryReplayMappingStore(Protocol):
    """Keeps primary replay mappings by code."""

    def find(self, code: str) -> PrimaryReplayMapping | None: ...

    def save(self, item: PrimaryReplayMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryReplayMapping]: ...


@dataclass
class MemoryPrimaryReplayMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryReplayMapping]
    order: list[str]

    def find(self, code: str) -> PrimaryReplayMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryReplayMapping) -> None:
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

    def list(self) -> list[PrimaryReplayMapping]:
        out: list[PrimaryReplayMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_replay_mapping_store() -> PrimaryReplayMappingStore:
    return MemoryPrimaryReplayMappingStore(items={}, order=[])


@dataclass
class CachedPrimaryReplayMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryReplayMappingStore
    entries: dict[str, PrimaryReplayMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryReplayMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryReplayMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryReplayMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryReplayMapping]:
        return self.inner.list()


def new_cached_primary_replay_mapping_store(
    inner: MemoryPrimaryReplayMappingStore,
    ttl: int,
    clock: Clock,
) -> PrimaryReplayMappingStore:
    return CachedPrimaryReplayMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryReplayMappingQuery:
    """Selects primary replay mappings. Empty fields match all."""

    channel: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryReplayMapping) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryReplayMapping]) -> list[PrimaryReplayMapping]:
        matched: list[PrimaryReplayMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_replay_mappings(
    store: PrimaryReplayMappingStore,
    query: PrimaryReplayMappingQuery,
) -> list[PrimaryReplayMapping]:
    return query.apply(store.list())


class PrimaryReplayMappingModifier(Protocol):
    """One step of the primary replay mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryReplayMapping, value: float) -> float: ...


@dataclass
class PercentPrimaryReplayMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryReplayMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPrimaryReplayMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryReplayMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredPrimaryReplayMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryReplayMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumPrimaryReplayMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryReplayMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapPrimaryReplayMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryReplayMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedPrimaryReplayMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryReplayMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryReplayMappingEngine:
    """Runs the primary replay mapping steps in order and keeps a trace of each."""

    steps: list[PrimaryReplayMappingModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryReplayMapping) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[PrimaryReplayMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_replay_mapping_engine(flags: Registry) -> PrimaryReplayMappingEngine:
    return PrimaryReplayMappingEngine(
        steps=[PercentPrimaryReplayMappingAdjuster(percent=-16.6), RoundingPrimaryReplayMappingAdjuster(step=0.25), TieredPrimaryReplayMappingAdjuster(bounds=[1097.0, 1586.0, 1912.0, 9378.0], rates=[0.96, 1.03, 1.02, 0.84]), MinimumPrimaryReplayMappingAdjuster(minimum=11.7), CapPrimaryReplayMappingAdjuster(cap=49739.0), FlaggedPrimaryReplayMappingAdjuster(flags=flags, flag="primary-replay-mapping-seasonal", percent=-1.1)],
        trace=[],
        floor=1.6,
        ceiling=2592.9,
    )


@dataclass
class PrimaryReplayMappingView:
    """How screens and exports show a primary replay mapping."""

    code: str
    title: str
    ceiling: str
    channel: str
    weight: str
    status_label: str


def to_primary_replay_mapping_view(item: PrimaryReplayMapping) -> PrimaryReplayMappingView:
    return PrimaryReplayMappingView(
        code=item.code,
        title=item.title,
        ceiling=format(item.ceiling, ".2f"),
        channel=item.channel,
        weight=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_primary_replay_mapping_views(items: list[PrimaryReplayMapping]) -> list[PrimaryReplayMappingView]:
    views: list[PrimaryReplayMappingView] = []
    for item in items:
        views.append(to_primary_replay_mapping_view(item))
    return views


def sum_primary_replay_mapping_view(view: PrimaryReplayMappingView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_weight = float(view.weight)
    return parsed_ceiling + parsed_weight


def primary_replay_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.12
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def primary_replay_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def normalize_primary_replay_mapping_code(code: str) -> str:
    """Puts a primary replay mapping code in its canonical PRM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PRM-"):
        return clean
    return f"PRM-{clean.replace(' ', '-')}"


def merge_primary_replay_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
