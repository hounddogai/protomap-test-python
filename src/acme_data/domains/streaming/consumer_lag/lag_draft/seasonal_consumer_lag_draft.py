"""Seasonal consumer lag drafts: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class SeasonalConsumerLagDraftStatus(StrEnum):
    """Where a seasonal consumer lag draft is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SeasonalConsumerLagDraft:
    """A seasonal consumer lag draft as the consumer lag team keeps it."""

    code: str
    name: str
    maximum: float
    budget: float
    channel: str
    sample_rate: float
    status: SeasonalConsumerLagDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalConsumerLagDraftStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SeasonalConsumerLagDraftStatus) -> bool:
        match self.status:
            case SeasonalConsumerLagDraftStatus.OPEN:
                return next_ == SeasonalConsumerLagDraftStatus.ARCHIVED
            case SeasonalConsumerLagDraftStatus.IN_REVIEW:
                return next_ == SeasonalConsumerLagDraftStatus.ARCHIVED
            case SeasonalConsumerLagDraftStatus.RESOLVED:
                return next_ == SeasonalConsumerLagDraftStatus.REOPENED
            case SeasonalConsumerLagDraftStatus.REOPENED:
                match next_:
                    case SeasonalConsumerLagDraftStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalConsumerLagDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal consumer lag draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_load(self) -> float:
        return round(self.budget + self.maximum, 2)

    def copy(self) -> SeasonalConsumerLagDraft:
        return SeasonalConsumerLagDraft(
            code=self.code,
            name=self.name,
            maximum=self.maximum,
            budget=self.budget,
            channel=self.channel,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_seasonal_consumer_lag_draft(code: str, name: str) -> SeasonalConsumerLagDraft:
    """Starts a seasonal consumer lag draft in status open."""
    return SeasonalConsumerLagDraft(
        code=code,
        name=name,
        maximum=0.0,
        budget=0.0,
        channel="",
        sample_rate=0.0,
        status=SeasonalConsumerLagDraftStatus.OPEN,
    )


class SeasonalConsumerLagDraftStore(Protocol):
    """Keeps seasonal consumer lag drafts by code."""

    def find(self, code: str) -> SeasonalConsumerLagDraft | None: ...

    def save(self, item: SeasonalConsumerLagDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalConsumerLagDraft]: ...


@dataclass
class MemorySeasonalConsumerLagDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalConsumerLagDraft]
    order: list[str]

    def find(self, code: str) -> SeasonalConsumerLagDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalConsumerLagDraft) -> None:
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

    def list(self) -> list[SeasonalConsumerLagDraft]:
        out: list[SeasonalConsumerLagDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_consumer_lag_draft_store() -> SeasonalConsumerLagDraftStore:
    return MemorySeasonalConsumerLagDraftStore(items={}, order=[])


@dataclass
class CachedSeasonalConsumerLagDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalConsumerLagDraftStore
    entries: dict[str, SeasonalConsumerLagDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalConsumerLagDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalConsumerLagDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalConsumerLagDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalConsumerLagDraft]:
        return self.inner.list()


def new_cached_seasonal_consumer_lag_draft_store(
    inner: MemorySeasonalConsumerLagDraftStore,
    ttl: int,
    clock: Clock,
) -> SeasonalConsumerLagDraftStore:
    return CachedSeasonalConsumerLagDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalConsumerLagDraftQuery:
    """Selects seasonal consumer lag drafts. Empty fields match all."""

    channel: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalConsumerLagDraft) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalConsumerLagDraft]) -> list[SeasonalConsumerLagDraft]:
        matched: list[SeasonalConsumerLagDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_consumer_lag_drafts(
    store: SeasonalConsumerLagDraftStore,
    query: SeasonalConsumerLagDraftQuery,
) -> list[SeasonalConsumerLagDraft]:
    return query.apply(store.list())


class SeasonalConsumerLagDraftFactor(Protocol):
    """One step of the seasonal consumer lag draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalConsumerLagDraft, value: float) -> float: ...


@dataclass
class MinimumSeasonalConsumerLagDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalConsumerLagDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SeasonalConsumerLagDraftBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: SeasonalConsumerLagDraft, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class CapSeasonalConsumerLagDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalConsumerLagDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentSeasonalConsumerLagDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalConsumerLagDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelSeasonalConsumerLagDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: SeasonalConsumerLagDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedSeasonalConsumerLagDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalConsumerLagDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalConsumerLagDraftEngine:
    """Runs the seasonal consumer lag draft steps in order and keeps a trace of each."""

    steps: list[SeasonalConsumerLagDraftFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SeasonalConsumerLagDraft) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalConsumerLagDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_seasonal_consumer_lag_draft_engine(flags: Registry) -> SeasonalConsumerLagDraftEngine:
    return SeasonalConsumerLagDraftEngine(
        steps=[MinimumSeasonalConsumerLagDraftAdjuster(minimum=44.4), SeasonalConsumerLagDraftBudgetOffsetAdjuster(weight=0.95), CapSeasonalConsumerLagDraftAdjuster(cap=41282.0), PercentSeasonalConsumerLagDraftAdjuster(percent=-24.0), ChannelSeasonalConsumerLagDraftAdjuster(factors={"central": 1.05, "online": 1.08}), FlaggedSeasonalConsumerLagDraftAdjuster(flags=flags, flag="seasonal-consumer-lag-draft-lenient", percent=3.2)],
        trace=[],
        floor=4.3,
        ceiling=56058.0,
    )


@dataclass
class SeasonalConsumerLagDraftView:
    """How screens and exports show a seasonal consumer lag draft."""

    code: str
    name_text: str
    maximum_text: str
    budget: str
    channel: str
    sample_rate: str
    status_label: str


def to_seasonal_consumer_lag_draft_view(item: SeasonalConsumerLagDraft) -> SeasonalConsumerLagDraftView:
    return SeasonalConsumerLagDraftView(
        code=truncate(item.code, 80),
        name_text=item.name,
        maximum_text=format(item.maximum, ".2f"),
        budget=format(item.budget, ".2f"),
        channel=item.channel,
        sample_rate=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_consumer_lag_draft_views(
    items: list[SeasonalConsumerLagDraft],
) -> list[SeasonalConsumerLagDraftView]:
    views: list[SeasonalConsumerLagDraftView] = []
    for item in items:
        views.append(to_seasonal_consumer_lag_draft_view(item))
    return views


def sum_seasonal_consumer_lag_draft_view(view: SeasonalConsumerLagDraftView) -> float:
    parsed_maximum = float(view.maximum_text)
    parsed_budget = float(view.budget)
    parsed_sample_rate = float(view.sample_rate)
    return parsed_maximum + parsed_budget + parsed_sample_rate


def classify_seasonal_consumer_lag_draft(score: float) -> str:
    """Names the band a seasonal consumer lag draft score falls in."""
    if score < 25.2:
        return "minimal"
    if score < 99.8:
        return "elevated"
    return "critical"


def probe_seasonal_consumer_lag_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-consumer-lag-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
