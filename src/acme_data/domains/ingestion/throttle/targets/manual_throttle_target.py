"""Manual throttle targets: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ManualThrottleTargetStatus(StrEnum):
    """Where a manual throttle target is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ManualThrottleTarget:
    """One manual throttle target, with what the planners need to act on it."""

    code: str
    label: str
    timezone: str
    ceiling: float
    minimum: float
    name: str
    status: ManualThrottleTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualThrottleTargetStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ManualThrottleTargetStatus) -> bool:
        match self.status:
            case ManualThrottleTargetStatus.IDLE:
                match next_:
                    case ManualThrottleTargetStatus.READY | ManualThrottleTargetStatus.STOPPED:
                        return True
                return False
            case ManualThrottleTargetStatus.WARMING:
                return next_ == ManualThrottleTargetStatus.DRAINING or next_ == ManualThrottleTargetStatus.STOPPED
            case ManualThrottleTargetStatus.READY:
                return next_ == ManualThrottleTargetStatus.DRAINING or next_ == ManualThrottleTargetStatus.STOPPED
            case ManualThrottleTargetStatus.DRAINING:
                match next_:
                    case ManualThrottleTargetStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualThrottleTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual throttle target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'manual throttle target'} {self.code}"

    def effective_volume(self) -> float:
        return round(self.ceiling - self.minimum, 2)

    def copy(self) -> ManualThrottleTarget:
        return ManualThrottleTarget(
            code=self.code,
            label=self.label,
            timezone=self.timezone,
            ceiling=self.ceiling,
            minimum=self.minimum,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_throttle_target(code: str, label: str) -> ManualThrottleTarget:
    """Starts a manual throttle target in status idle."""
    return ManualThrottleTarget(
        code=code,
        label=label,
        timezone="",
        ceiling=0.0,
        minimum=0.0,
        name="",
        status=ManualThrottleTargetStatus.IDLE,
    )


class ManualThrottleTargetStore(Protocol):
    """Keeps manual throttle targets by code."""

    def find(self, code: str) -> ManualThrottleTarget | None: ...

    def save(self, item: ManualThrottleTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualThrottleTarget]: ...


@dataclass
class MemoryManualThrottleTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualThrottleTarget]
    order: list[str]

    def find(self, code: str) -> ManualThrottleTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualThrottleTarget) -> None:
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

    def list(self) -> list[ManualThrottleTarget]:
        out: list[ManualThrottleTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_throttle_target_store() -> ManualThrottleTargetStore:
    return MemoryManualThrottleTargetStore(items={}, order=[])


@dataclass
class CachedManualThrottleTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualThrottleTargetStore
    entries: dict[str, ManualThrottleTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualThrottleTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualThrottleTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualThrottleTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualThrottleTarget]:
        return self.inner.list()


def new_cached_manual_throttle_target_store(
    inner: MemoryManualThrottleTargetStore,
    ttl: int,
    clock: Clock,
) -> ManualThrottleTargetStore:
    return CachedManualThrottleTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualThrottleTargetQuery:
    """Selects manual throttle targets. Empty fields match all."""

    label: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualThrottleTarget) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualThrottleTarget]) -> list[ManualThrottleTarget]:
        matched: list[ManualThrottleTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_throttle_targets(
    store: ManualThrottleTargetStore,
    query: ManualThrottleTargetQuery,
) -> list[ManualThrottleTarget]:
    return query.apply(store.list())


class ManualThrottleTargetStep(Protocol):
    """One step of the manual throttle target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualThrottleTarget, value: float) -> float: ...


@dataclass
class LabelManualThrottleTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ManualThrottleTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedManualThrottleTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualThrottleTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredManualThrottleTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualThrottleTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ManualThrottleTargetCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: ManualThrottleTarget, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class CapManualThrottleTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualThrottleTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ManualThrottleTargetEngine:
    """Runs the manual throttle target steps in order and keeps a trace of each."""

    steps: list[ManualThrottleTargetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualThrottleTarget) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualThrottleTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_throttle_target_engine(flags: Registry) -> ManualThrottleTargetEngine:
    return ManualThrottleTargetEngine(
        steps=[LabelManualThrottleTargetAdjuster(factors={"retail": 1.04, "east": 1.09}), FlaggedManualThrottleTargetAdjuster(flags=flags, flag="manual-throttle-target-primary", percent=-8.6), TieredManualThrottleTargetAdjuster(bounds=[392.0, 2498.0, 8596.0], rates=[0.91, 1.15, 0.97]), ManualThrottleTargetCeilingOffsetAdjuster(weight=1.26), CapManualThrottleTargetAdjuster(cap=5696.0)],
        trace=[],
        floor=0.8,
        ceiling=36833.2,
    )


@dataclass
class ManualThrottleTargetView:
    """How screens and exports show a manual throttle target."""

    code: str
    label_text: str
    timezone: str
    ceiling: str
    minimum: str
    name_text: str
    status_label: str


def to_manual_throttle_target_view(item: ManualThrottleTarget) -> ManualThrottleTargetView:
    return ManualThrottleTargetView(
        code=item.code,
        label_text=truncate(item.label, 120),
        timezone=item.timezone,
        ceiling=format(item.ceiling, ".2f"),
        minimum=format(item.minimum, ".2f"),
        name_text=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_manual_throttle_target_views(items: list[ManualThrottleTarget]) -> list[ManualThrottleTargetView]:
    views: list[ManualThrottleTargetView] = []
    for item in items:
        views.append(to_manual_throttle_target_view(item))
    return views


def sum_manual_throttle_target_view(view: ManualThrottleTargetView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_minimum = float(view.minimum)
    return parsed_ceiling + parsed_minimum


def normalize_manual_throttle_target_code(code: str) -> str:
    """Puts a manual throttle target code in its canonical MTT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MTT-"):
        return clean
    return f"MTT-{clean.replace(' ', '-')}"


def manual_throttle_target_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
