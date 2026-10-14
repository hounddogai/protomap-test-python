"""Regional parameter entries: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RegionalParameterEntryStatus(StrEnum):
    """Where a regional parameter entry is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RegionalParameterEntry:
    """One regional parameter entry, with what the planners need to act on it."""

    code: str
    label: str
    dataset_id: str
    score: float
    starts_at: int
    revision: int
    locale: str
    updated_at: int
    status: RegionalParameterEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalParameterEntryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalParameterEntryStatus) -> bool:
        match self.status:
            case RegionalParameterEntryStatus.CREATED:
                return next_ == RegionalParameterEntryStatus.VALIDATED
            case RegionalParameterEntryStatus.VALIDATED:
                return next_ == RegionalParameterEntryStatus.RETIRED
            case RegionalParameterEntryStatus.PUBLISHED:
                return next_ == RegionalParameterEntryStatus.RETIRED
        return False

    def move_to(self, next_: RegionalParameterEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional parameter entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_volume(self) -> float:
        return round(float(self.updated_at) - float(self.starts_at), 2)

    def copy(self) -> RegionalParameterEntry:
        return RegionalParameterEntry(
            code=self.code,
            label=self.label,
            dataset_id=self.dataset_id,
            score=self.score,
            starts_at=self.starts_at,
            revision=self.revision,
            locale=self.locale,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_regional_parameter_entry(code: str, label: str) -> RegionalParameterEntry:
    """Starts a regional parameter entry in status created."""
    return RegionalParameterEntry(
        code=code,
        label=label,
        dataset_id="",
        score=0.0,
        starts_at=0,
        revision=0,
        locale="",
        updated_at=0,
        status=RegionalParameterEntryStatus.CREATED,
    )


class RegionalParameterEntryStore(Protocol):
    """Keeps regional parameter entries by code."""

    def find(self, code: str) -> RegionalParameterEntry | None: ...

    def save(self, item: RegionalParameterEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalParameterEntry]: ...


@dataclass
class MemoryRegionalParameterEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalParameterEntry]
    order: list[str]

    def find(self, code: str) -> RegionalParameterEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalParameterEntry) -> None:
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

    def list(self) -> list[RegionalParameterEntry]:
        out: list[RegionalParameterEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_parameter_entry_store() -> RegionalParameterEntryStore:
    return MemoryRegionalParameterEntryStore(items={}, order=[])


@dataclass
class CachedRegionalParameterEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalParameterEntryStore
    entries: dict[str, RegionalParameterEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalParameterEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalParameterEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalParameterEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalParameterEntry]:
        return self.inner.list()


def new_cached_regional_parameter_entry_store(
    inner: MemoryRegionalParameterEntryStore,
    ttl: int,
    clock: Clock,
) -> RegionalParameterEntryStore:
    return CachedRegionalParameterEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalParameterEntryQuery:
    """Selects regional parameter entries. Empty fields match all."""

    locale: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalParameterEntry) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalParameterEntry]) -> list[RegionalParameterEntry]:
        matched: list[RegionalParameterEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_parameter_entries(
    store: RegionalParameterEntryStore,
    query: RegionalParameterEntryQuery,
) -> list[RegionalParameterEntry]:
    return query.apply(store.list())


class RegionalParameterEntryModifier(Protocol):
    """One step of the regional parameter entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalParameterEntry, value: float) -> float: ...


@dataclass
class MinimumRegionalParameterEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalParameterEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredRegionalParameterEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalParameterEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapRegionalParameterEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalParameterEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedRegionalParameterEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalParameterEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentRegionalParameterEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalParameterEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LocaleRegionalParameterEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: RegionalParameterEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RegionalParameterEntryEngine:
    """Runs the regional parameter entry steps in order and keeps a trace of each."""

    steps: list[RegionalParameterEntryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RegionalParameterEntry) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[RegionalParameterEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_regional_parameter_entry_engine(flags: Registry) -> RegionalParameterEntryEngine:
    return RegionalParameterEntryEngine(
        steps=[MinimumRegionalParameterEntryAdjuster(minimum=45.9), TieredRegionalParameterEntryAdjuster(bounds=[1864.0, 3429.0], rates=[0.97, 1.08]), CapRegionalParameterEntryAdjuster(cap=22067.0), FlaggedRegionalParameterEntryAdjuster(flags=flags, flag="regional-parameter-entry-adaptive", percent=1.4), PercentRegionalParameterEntryAdjuster(percent=7.6), LocaleRegionalParameterEntryAdjuster(factors={"central": 1.32, "retail": 0.81})],
        trace=[],
        floor=3.9,
        ceiling=89818.8,
    )


@dataclass
class RegionalParameterEntryView:
    """How screens and exports show a regional parameter entry."""

    code: str
    label: str
    dataset_id: str
    score_text: str
    starts_at: str
    revision: str
    locale_text: str
    updated_at: str
    status_label: str


def to_regional_parameter_entry_view(item: RegionalParameterEntry) -> RegionalParameterEntryView:
    return RegionalParameterEntryView(
        code=item.code,
        label=truncate(item.label, 120),
        dataset_id=item.dataset_id,
        score_text=format(item.score, ".2f"),
        starts_at=str(item.starts_at),
        revision=str(item.revision),
        locale_text=item.locale,
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_regional_parameter_entry_views(items: list[RegionalParameterEntry]) -> list[RegionalParameterEntryView]:
    views: list[RegionalParameterEntryView] = []
    for item in items:
        views.append(to_regional_parameter_entry_view(item))
    return views


def sum_regional_parameter_entry_view(view: RegionalParameterEntryView) -> float:
    parsed_score = float(view.score_text)
    parsed_starts_at = int(view.starts_at)
    parsed_revision = int(view.revision)
    return parsed_score + float(parsed_starts_at) + float(parsed_revision)


def probe_regional_parameter_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-parameter-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_parameter_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def regional_parameter_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16009.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16009.0:
            break
        spent += amount
        accepted += 1
    return accepted


def regional_parameter_entry_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
