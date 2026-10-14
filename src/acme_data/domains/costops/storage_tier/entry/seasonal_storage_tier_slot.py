"""Seasonal storage tier slots: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class SeasonalStorageTierSlotStatus(StrEnum):
    """Where a seasonal storage tier slot is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SeasonalStorageTierSlot:
    """One seasonal storage tier slot, with what the planners need to act on it."""

    code: str
    title: str
    version: int
    job_id: str
    owner_team: str
    visible: bool
    checksum: str
    minimum: float
    rate: float
    status: SeasonalStorageTierSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalStorageTierSlotStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalStorageTierSlotStatus) -> bool:
        match self.status:
            case SeasonalStorageTierSlotStatus.REQUESTED:
                return next_ == SeasonalStorageTierSlotStatus.GRANTED or next_ == SeasonalStorageTierSlotStatus.REVOKED
            case SeasonalStorageTierSlotStatus.GRANTED:
                match next_:
                    case SeasonalStorageTierSlotStatus.REVOKED | SeasonalStorageTierSlotStatus.EXPIRED:
                        return True
                return False
            case SeasonalStorageTierSlotStatus.REVOKED:
                match next_:
                    case SeasonalStorageTierSlotStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalStorageTierSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal storage tier slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_total(self) -> float:
        return round(self.minimum + float(self.version), 2)

    def copy(self) -> SeasonalStorageTierSlot:
        return SeasonalStorageTierSlot(
            code=self.code,
            title=self.title,
            version=self.version,
            job_id=self.job_id,
            owner_team=self.owner_team,
            visible=self.visible,
            checksum=self.checksum,
            minimum=self.minimum,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_seasonal_storage_tier_slot(code: str, title: str) -> SeasonalStorageTierSlot:
    """Starts a seasonal storage tier slot in status requested."""
    return SeasonalStorageTierSlot(
        code=code,
        title=title,
        version=0,
        job_id="",
        owner_team="",
        visible=False,
        checksum="",
        minimum=0.0,
        rate=0.0,
        status=SeasonalStorageTierSlotStatus.REQUESTED,
    )


class SeasonalStorageTierSlotStore(Protocol):
    """Keeps seasonal storage tier slots by code."""

    def find(self, code: str) -> SeasonalStorageTierSlot | None: ...

    def save(self, item: SeasonalStorageTierSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalStorageTierSlot]: ...


@dataclass
class MemorySeasonalStorageTierSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalStorageTierSlot]
    order: list[str]

    def find(self, code: str) -> SeasonalStorageTierSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalStorageTierSlot) -> None:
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

    def list(self) -> list[SeasonalStorageTierSlot]:
        out: list[SeasonalStorageTierSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_storage_tier_slot_store() -> SeasonalStorageTierSlotStore:
    return MemorySeasonalStorageTierSlotStore(items={}, order=[])


@dataclass
class CachedSeasonalStorageTierSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalStorageTierSlotStore
    entries: dict[str, SeasonalStorageTierSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalStorageTierSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalStorageTierSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalStorageTierSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalStorageTierSlot]:
        return self.inner.list()


def new_cached_seasonal_storage_tier_slot_store(
    inner: MemorySeasonalStorageTierSlotStore,
    ttl: int,
    clock: Clock,
) -> SeasonalStorageTierSlotStore:
    return CachedSeasonalStorageTierSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalStorageTierSlotQuery:
    """Selects seasonal storage tier slots. Empty fields match all."""

    owner_team: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalStorageTierSlot) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalStorageTierSlot]) -> list[SeasonalStorageTierSlot]:
        matched: list[SeasonalStorageTierSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_storage_tier_slots(
    store: SeasonalStorageTierSlotStore,
    query: SeasonalStorageTierSlotQuery,
) -> list[SeasonalStorageTierSlot]:
    return query.apply(store.list())


class SeasonalStorageTierSlotFactor(Protocol):
    """One step of the seasonal storage tier slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalStorageTierSlot, value: float) -> float: ...


@dataclass
class CapSeasonalStorageTierSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalStorageTierSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingSeasonalStorageTierSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalStorageTierSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredSeasonalStorageTierSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalStorageTierSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumSeasonalStorageTierSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalStorageTierSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedSeasonalStorageTierSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalStorageTierSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class OwnerTeamSeasonalStorageTierSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: SeasonalStorageTierSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SeasonalStorageTierSlotEngine:
    """Runs the seasonal storage tier slot steps in order and keeps a trace of each."""

    steps: list[SeasonalStorageTierSlotFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalStorageTierSlot) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalStorageTierSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_storage_tier_slot_engine(flags: Registry) -> SeasonalStorageTierSlotEngine:
    return SeasonalStorageTierSlotEngine(
        steps=[CapSeasonalStorageTierSlotAdjuster(cap=10932.0), RoundingSeasonalStorageTierSlotAdjuster(step=1.0), TieredSeasonalStorageTierSlotAdjuster(bounds=[4571.0, 6237.0, 9381.0], rates=[1.07, 1.04, 1.19]), MinimumSeasonalStorageTierSlotAdjuster(minimum=13.5), FlaggedSeasonalStorageTierSlotAdjuster(flags=flags, flag="seasonal-storage-tier-slot-strict", percent=7.5), OwnerTeamSeasonalStorageTierSlotAdjuster(factors={"central": 1.32, "west": 0.82, "retail": 0.78})],
        trace=[],
        floor=3.7,
        ceiling=8791.8,
    )


@dataclass
class SeasonalStorageTierSlotView:
    """How screens and exports show a seasonal storage tier slot."""

    code_text: str
    title: str
    version: str
    job_id: str
    owner_team: str
    visible: str
    checksum: str
    minimum: str
    rate: str
    status_label: str


def to_seasonal_storage_tier_slot_view(item: SeasonalStorageTierSlot) -> SeasonalStorageTierSlotView:
    return SeasonalStorageTierSlotView(
        code_text=item.code,
        title=truncate(item.title, 120),
        version=str(item.version),
        job_id=item.job_id,
        owner_team=item.owner_team,
        visible=f"{item.visible}",
        checksum=item.checksum,
        minimum=format(item.minimum, ".2f"),
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_storage_tier_slot_views(items: list[SeasonalStorageTierSlot]) -> list[SeasonalStorageTierSlotView]:
    views: list[SeasonalStorageTierSlotView] = []
    for item in items:
        views.append(to_seasonal_storage_tier_slot_view(item))
    return views


def sum_seasonal_storage_tier_slot_view(view: SeasonalStorageTierSlotView) -> float:
    parsed_version = int(view.version)
    parsed_minimum = float(view.minimum)
    parsed_rate = float(view.rate)
    return float(parsed_version) + parsed_minimum + parsed_rate


def classify_seasonal_storage_tier_slot(score: float) -> str:
    """Names the band a seasonal storage tier slot score falls in."""
    if score < 3.7:
        return "low"
    if score < 57.8:
        return "medium"
    if score < 64.4:
        return "watch"
    if score < 77.4:
        return "critical"
    return "high"


def seasonal_storage_tier_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.9
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def seasonal_storage_tier_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def seasonal_storage_tier_slot_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
