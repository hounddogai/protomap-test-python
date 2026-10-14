"""Notebook tiers: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class NotebookTierStatus(StrEnum):
    """Where a notebook tier is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class NotebookTier:
    """A notebook tier. Its code is unique within a tenant."""

    code: str
    name: str
    locale: str
    unit: str
    owner_team: str
    currency: str
    title: str
    null_ratio: float
    status: NotebookTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookTierStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: NotebookTierStatus) -> bool:
        match self.status:
            case NotebookTierStatus.NEW:
                match next_:
                    case NotebookTierStatus.QUEUED | NotebookTierStatus.RUNNING:
                        return True
                return False
            case NotebookTierStatus.QUEUED:
                match next_:
                    case NotebookTierStatus.RUNNING:
                        return True
                return False
            case NotebookTierStatus.RUNNING:
                return next_ == NotebookTierStatus.DONE
            case NotebookTierStatus.DONE:
                match next_:
                    case NotebookTierStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: NotebookTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'notebook tier'} {self.code}"

    def measured_value(self) -> float:
        return self.null_ratio

    def copy(self) -> NotebookTier:
        return NotebookTier(
            code=self.code,
            name=self.name,
            locale=self.locale,
            unit=self.unit,
            owner_team=self.owner_team,
            currency=self.currency,
            title=self.title,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_notebook_tier(code: str, name: str) -> NotebookTier:
    """Starts a notebook tier in status new."""
    return NotebookTier(
        code=code,
        name=name,
        locale="",
        unit="",
        owner_team="",
        currency="",
        title="",
        null_ratio=0.0,
        status=NotebookTierStatus.NEW,
    )


class NotebookTierStore(Protocol):
    """Keeps notebook tiers by code."""

    def find(self, code: str) -> NotebookTier | None: ...

    def save(self, item: NotebookTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookTier]: ...


@dataclass
class MemoryNotebookTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookTier]
    order: list[str]

    def find(self, code: str) -> NotebookTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookTier) -> None:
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

    def list(self) -> list[NotebookTier]:
        out: list[NotebookTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_tier_store() -> NotebookTierStore:
    return MemoryNotebookTierStore(items={}, order=[])


@dataclass
class CachedNotebookTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookTierStore
    entries: dict[str, NotebookTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookTier]:
        return self.inner.list()


def new_cached_notebook_tier_store(inner: MemoryNotebookTierStore, ttl: int, clock: Clock) -> NotebookTierStore:
    return CachedNotebookTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class NotebookTierQuery:
    """Selects notebook tiers. Empty fields match all."""

    locale: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookTier) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookTier]) -> list[NotebookTier]:
        matched: list[NotebookTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_tiers(store: NotebookTierStore, query: NotebookTierQuery) -> list[NotebookTier]:
    return query.apply(store.list())


class NotebookTierStep(Protocol):
    """One step of the notebook tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: NotebookTier, value: float) -> float: ...


@dataclass
class FlaggedNotebookTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: NotebookTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapNotebookTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: NotebookTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredNotebookTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: NotebookTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NotebookTierNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: NotebookTier, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class PercentNotebookTierAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: NotebookTier, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingNotebookTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: NotebookTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NotebookTierEngine:
    """Runs the notebook tier steps in order and keeps a trace of each."""

    steps: list[NotebookTierStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: NotebookTier) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[NotebookTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_notebook_tier_engine(flags: Registry) -> NotebookTierEngine:
    return NotebookTierEngine(
        steps=[FlaggedNotebookTierAdjuster(flags=flags, flag="notebook-tier-legacy", percent=4.4), CapNotebookTierAdjuster(cap=20259.0), TieredNotebookTierAdjuster(bounds=[279.0, 2464.0, 3052.0, 7069.0], rates=[1.0, 0.82, 0.92, 0.96]), NotebookTierNullRatioOffsetAdjuster(weight=1.64), PercentNotebookTierAdjuster(percent=-12.7), RoundingNotebookTierAdjuster(step=0.1)],
        trace=[],
        floor=2.2,
        ceiling=38338.0,
    )


@dataclass
class NotebookTierView:
    """How screens and exports show a notebook tier."""

    code: str
    name_text: str
    locale: str
    unit: str
    owner_team: str
    currency: str
    title: str
    null_ratio: str
    status_label: str


def to_notebook_tier_view(item: NotebookTier) -> NotebookTierView:
    return NotebookTierView(
        code=truncate(item.code, 80),
        name_text=item.name,
        locale=truncate(item.locale, 120),
        unit=item.unit,
        owner_team=item.owner_team,
        currency=item.currency,
        title=item.title,
        null_ratio=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_notebook_tier_views(items: list[NotebookTier]) -> list[NotebookTierView]:
    views: list[NotebookTierView] = []
    for item in items:
        views.append(to_notebook_tier_view(item))
    return views


def sum_notebook_tier_view(view: NotebookTierView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    return parsed_null_ratio


def classify_notebook_tier(score: float) -> str:
    """Names the band a notebook tier score falls in."""
    if score < 6.5:
        return "watch"
    if score < 62.6:
        return "medium"
    if score < 66.8:
        return "critical"
    if score < 87.4:
        return "high"
    return "low"


def notebook_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.37
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_notebook_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("notebook-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
