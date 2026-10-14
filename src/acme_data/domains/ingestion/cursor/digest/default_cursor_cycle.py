"""Default cursor cycles: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class DefaultCursorCycleStatus(StrEnum):
    """Where a default cursor cycle is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DefaultCursorCycle:
    """A default cursor cycle. Its code is unique within a tenant."""

    code: str
    title: str
    summary: str
    partition: str
    contact_email: str
    pinned: bool
    feature_name: str
    rate: float
    region: str
    attempts: int
    status: DefaultCursorCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultCursorCycleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DefaultCursorCycleStatus) -> bool:
        match self.status:
            case DefaultCursorCycleStatus.PLANNED:
                match next_:
                    case DefaultCursorCycleStatus.IN_PROGRESS | DefaultCursorCycleStatus.COMPLETED:
                        return True
                return False
            case DefaultCursorCycleStatus.SCHEDULED:
                return next_ == DefaultCursorCycleStatus.COMPLETED or next_ == DefaultCursorCycleStatus.CANCELLED
            case DefaultCursorCycleStatus.IN_PROGRESS:
                match next_:
                    case DefaultCursorCycleStatus.COMPLETED:
                        return True
                return False
            case DefaultCursorCycleStatus.COMPLETED:
                return next_ == DefaultCursorCycleStatus.CANCELLED
        return False

    def move_to(self, next_: DefaultCursorCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default cursor cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_volume(self) -> float:
        return round(self.rate * float(self.attempts), 2)

    def copy(self) -> DefaultCursorCycle:
        return DefaultCursorCycle(
            code=self.code,
            title=self.title,
            summary=self.summary,
            partition=self.partition,
            contact_email=self.contact_email,
            pinned=self.pinned,
            feature_name=self.feature_name,
            rate=self.rate,
            region=self.region,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_default_cursor_cycle(code: str, title: str) -> DefaultCursorCycle:
    """Starts a default cursor cycle in status planned."""
    return DefaultCursorCycle(
        code=code,
        title=title,
        summary="",
        partition="",
        contact_email="",
        pinned=False,
        feature_name="",
        rate=0.0,
        region="",
        attempts=0,
        status=DefaultCursorCycleStatus.PLANNED,
    )


class DefaultCursorCycleStore(Protocol):
    """Keeps default cursor cycles by code."""

    def find(self, code: str) -> DefaultCursorCycle | None: ...

    def save(self, item: DefaultCursorCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultCursorCycle]: ...


@dataclass
class MemoryDefaultCursorCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultCursorCycle]
    order: list[str]

    def find(self, code: str) -> DefaultCursorCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultCursorCycle) -> None:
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

    def list(self) -> list[DefaultCursorCycle]:
        out: list[DefaultCursorCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_cursor_cycle_store() -> DefaultCursorCycleStore:
    return MemoryDefaultCursorCycleStore(items={}, order=[])


@dataclass
class CachedDefaultCursorCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultCursorCycleStore
    entries: dict[str, DefaultCursorCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultCursorCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultCursorCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultCursorCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultCursorCycle]:
        return self.inner.list()


def new_cached_default_cursor_cycle_store(
    inner: MemoryDefaultCursorCycleStore,
    ttl: int,
    clock: Clock,
) -> DefaultCursorCycleStore:
    return CachedDefaultCursorCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultCursorCycleQuery:
    """Selects default cursor cycles. Empty fields match all."""

    region: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultCursorCycle) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultCursorCycle]) -> list[DefaultCursorCycle]:
        matched: list[DefaultCursorCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_cursor_cycles(
    store: DefaultCursorCycleStore,
    query: DefaultCursorCycleQuery,
) -> list[DefaultCursorCycle]:
    return query.apply(store.list())


class DefaultCursorCycleStep(Protocol):
    """One step of the default cursor cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultCursorCycle, value: float) -> float: ...


@dataclass
class MinimumDefaultCursorCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultCursorCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentDefaultCursorCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultCursorCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionDefaultCursorCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: DefaultCursorCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedDefaultCursorCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultCursorCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDefaultCursorCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultCursorCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DefaultCursorCycleEngine:
    """Runs the default cursor cycle steps in order and keeps a trace of each."""

    steps: list[DefaultCursorCycleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultCursorCycle) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultCursorCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_cursor_cycle_engine(flags: Registry) -> DefaultCursorCycleEngine:
    return DefaultCursorCycleEngine(
        steps=[MinimumDefaultCursorCycleAdjuster(minimum=29.4), PercentDefaultCursorCycleAdjuster(percent=17.0), RegionDefaultCursorCycleAdjuster(factors={"central": 1.26, "west": 0.76, "north": 0.82}), FlaggedDefaultCursorCycleAdjuster(flags=flags, flag="default-cursor-cycle-adaptive", percent=-5.4), TieredDefaultCursorCycleAdjuster(bounds=[2909.0, 6556.0, 7373.0], rates=[1.16, 0.81, 1.04])],
        trace=[],
        floor=4.5,
        ceiling=81300.9,
    )


@dataclass
class DefaultCursorCycleView:
    """How screens and exports show a default cursor cycle."""

    code: str
    title_text: str
    summary: str
    partition: str
    contact_email_text: str
    pinned_text: str
    feature_name: str
    rate: str
    region: str
    attempts: str
    status_label: str


def to_default_cursor_cycle_view(item: DefaultCursorCycle) -> DefaultCursorCycleView:
    return DefaultCursorCycleView(
        code=truncate(item.code, 120),
        title_text=item.title,
        summary=item.summary,
        partition=truncate(item.partition, 40),
        contact_email_text=item.contact_email,
        pinned_text=f"{item.pinned}",
        feature_name=item.feature_name,
        rate=format(item.rate, ".2f"),
        region=item.region,
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_default_cursor_cycle_views(items: list[DefaultCursorCycle]) -> list[DefaultCursorCycleView]:
    views: list[DefaultCursorCycleView] = []
    for item in items:
        views.append(to_default_cursor_cycle_view(item))
    return views


def sum_default_cursor_cycle_view(view: DefaultCursorCycleView) -> float:
    parsed_rate = float(view.rate)
    parsed_attempts = int(view.attempts)
    return parsed_rate + float(parsed_attempts)


def default_cursor_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.98
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_default_cursor_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-cursor-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def default_cursor_cycle_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_default_cursor_cycle_code(code: str) -> str:
    """Puts a default cursor cycle code in its canonical DCC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DCC-"):
        return clean
    return f"DCC-{clean.replace(' ', '-')}"
