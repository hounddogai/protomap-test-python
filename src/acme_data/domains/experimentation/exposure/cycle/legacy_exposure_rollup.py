"""Legacy exposure rollups: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class LegacyExposureRollupStatus(StrEnum):
    """Where a legacy exposure rollup is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LegacyExposureRollup:
    """A legacy exposure rollup. Its code is unique within a tenant."""

    code: str
    name: str
    category: str
    job_id: str
    null_ratio: float
    reviewer: str
    window_days: int
    visible: bool
    status: LegacyExposureRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyExposureRollupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyExposureRollupStatus) -> bool:
        match self.status:
            case LegacyExposureRollupStatus.REQUESTED:
                return next_ == LegacyExposureRollupStatus.REVOKED
            case LegacyExposureRollupStatus.GRANTED:
                return next_ == LegacyExposureRollupStatus.EXPIRED
            case LegacyExposureRollupStatus.REVOKED:
                return next_ == LegacyExposureRollupStatus.EXPIRED
        return False

    def move_to(self, next_: LegacyExposureRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy exposure rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'legacy exposure rollup'} {self.code}"

    def adjusted_load(self) -> float:
        return round(float(self.window_days) + self.null_ratio, 2)

    def copy(self) -> LegacyExposureRollup:
        return LegacyExposureRollup(
            code=self.code,
            name=self.name,
            category=self.category,
            job_id=self.job_id,
            null_ratio=self.null_ratio,
            reviewer=self.reviewer,
            window_days=self.window_days,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_legacy_exposure_rollup(code: str, name: str) -> LegacyExposureRollup:
    """Starts a legacy exposure rollup in status requested."""
    return LegacyExposureRollup(
        code=code,
        name=name,
        category="",
        job_id="",
        null_ratio=0.0,
        reviewer="",
        window_days=0,
        visible=False,
        status=LegacyExposureRollupStatus.REQUESTED,
    )


class LegacyExposureRollupStore(Protocol):
    """Keeps legacy exposure rollups by code."""

    def find(self, code: str) -> LegacyExposureRollup | None: ...

    def save(self, item: LegacyExposureRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyExposureRollup]: ...


@dataclass
class MemoryLegacyExposureRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyExposureRollup]
    order: list[str]

    def find(self, code: str) -> LegacyExposureRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyExposureRollup) -> None:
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

    def list(self) -> list[LegacyExposureRollup]:
        out: list[LegacyExposureRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_exposure_rollup_store() -> LegacyExposureRollupStore:
    return MemoryLegacyExposureRollupStore(items={}, order=[])


@dataclass
class CachedLegacyExposureRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyExposureRollupStore
    entries: dict[str, LegacyExposureRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyExposureRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyExposureRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyExposureRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyExposureRollup]:
        return self.inner.list()


def new_cached_legacy_exposure_rollup_store(
    inner: MemoryLegacyExposureRollupStore,
    ttl: int,
    clock: Clock,
) -> LegacyExposureRollupStore:
    return CachedLegacyExposureRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyExposureRollupQuery:
    """Selects legacy exposure rollups. Empty fields match all."""

    category: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyExposureRollup) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyExposureRollup]) -> list[LegacyExposureRollup]:
        matched: list[LegacyExposureRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_exposure_rollups(
    store: LegacyExposureRollupStore,
    query: LegacyExposureRollupQuery,
) -> list[LegacyExposureRollup]:
    return query.apply(store.list())


class LegacyExposureRollupStep(Protocol):
    """One step of the legacy exposure rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyExposureRollup, value: float) -> float: ...


@dataclass
class RoundingLegacyExposureRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyExposureRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyExposureRollupNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: LegacyExposureRollup, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class TieredLegacyExposureRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyExposureRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumLegacyExposureRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyExposureRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedLegacyExposureRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyExposureRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyExposureRollupEngine:
    """Runs the legacy exposure rollup steps in order and keeps a trace of each."""

    steps: list[LegacyExposureRollupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LegacyExposureRollup) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[LegacyExposureRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_legacy_exposure_rollup_engine(flags: Registry) -> LegacyExposureRollupEngine:
    return LegacyExposureRollupEngine(
        steps=[RoundingLegacyExposureRollupAdjuster(step=0.25), LegacyExposureRollupNullRatioOffsetAdjuster(weight=0.99), TieredLegacyExposureRollupAdjuster(bounds=[747.0, 1241.0, 9779.0], rates=[1.19, 1.15, 0.89]), MinimumLegacyExposureRollupAdjuster(minimum=16.2), FlaggedLegacyExposureRollupAdjuster(flags=flags, flag="legacy-exposure-rollup-lenient", percent=-6.6)],
        trace=[],
        floor=0.0,
        ceiling=46942.4,
    )


@dataclass
class LegacyExposureRollupView:
    """How screens and exports show a legacy exposure rollup."""

    code_text: str
    name: str
    category_text: str
    job_id: str
    null_ratio_text: str
    reviewer: str
    window_days: str
    visible: str
    status_label: str


def to_legacy_exposure_rollup_view(item: LegacyExposureRollup) -> LegacyExposureRollupView:
    return LegacyExposureRollupView(
        code_text=item.code,
        name=item.name,
        category_text=item.category,
        job_id=item.job_id,
        null_ratio_text=format(item.null_ratio, ".2f"),
        reviewer=item.reviewer,
        window_days=str(item.window_days),
        visible=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_legacy_exposure_rollup_views(items: list[LegacyExposureRollup]) -> list[LegacyExposureRollupView]:
    views: list[LegacyExposureRollupView] = []
    for item in items:
        views.append(to_legacy_exposure_rollup_view(item))
    return views


def sum_legacy_exposure_rollup_view(view: LegacyExposureRollupView) -> float:
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_window_days = int(view.window_days)
    return parsed_null_ratio + float(parsed_window_days)


def legacy_exposure_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def merge_legacy_exposure_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
