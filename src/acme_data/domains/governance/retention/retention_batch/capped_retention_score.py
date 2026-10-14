"""Capped retention scores: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CappedRetentionScoreStatus(StrEnum):
    """Where a capped retention score is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedRetentionScore:
    """The record of a capped retention score and its current status."""

    code: str
    title: str
    created_at: int
    sequence: int
    segment: str
    pinned: bool
    margin: float
    label: str
    status: CappedRetentionScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedRetentionScoreStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedRetentionScoreStatus) -> bool:
        match self.status:
            case CappedRetentionScoreStatus.DRAFT:
                return next_ == CappedRetentionScoreStatus.PENDING
            case CappedRetentionScoreStatus.PENDING:
                return next_ == CappedRetentionScoreStatus.ACTIVE
            case CappedRetentionScoreStatus.ACTIVE:
                return next_ == CappedRetentionScoreStatus.CLOSED
            case CappedRetentionScoreStatus.SUSPENDED:
                match next_:
                    case CappedRetentionScoreStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedRetentionScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped retention score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_load(self) -> float:
        return round(float(self.sequence) + self.margin, 2)

    def copy(self) -> CappedRetentionScore:
        return CappedRetentionScore(
            code=self.code,
            title=self.title,
            created_at=self.created_at,
            sequence=self.sequence,
            segment=self.segment,
            pinned=self.pinned,
            margin=self.margin,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_capped_retention_score(code: str, title: str) -> CappedRetentionScore:
    """Starts a capped retention score in status draft."""
    return CappedRetentionScore(
        code=code,
        title=title,
        created_at=0,
        sequence=0,
        segment="",
        pinned=False,
        margin=0.0,
        label="",
        status=CappedRetentionScoreStatus.DRAFT,
    )


class CappedRetentionScoreStore(Protocol):
    """Keeps capped retention scores by code."""

    def find(self, code: str) -> CappedRetentionScore | None: ...

    def save(self, item: CappedRetentionScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedRetentionScore]: ...


@dataclass
class MemoryCappedRetentionScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedRetentionScore]
    order: list[str]

    def find(self, code: str) -> CappedRetentionScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedRetentionScore) -> None:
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

    def list(self) -> list[CappedRetentionScore]:
        out: list[CappedRetentionScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_retention_score_store() -> CappedRetentionScoreStore:
    return MemoryCappedRetentionScoreStore(items={}, order=[])


@dataclass
class CachedCappedRetentionScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedRetentionScoreStore
    entries: dict[str, CappedRetentionScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedRetentionScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedRetentionScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedRetentionScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedRetentionScore]:
        return self.inner.list()


def new_cached_capped_retention_score_store(
    inner: MemoryCappedRetentionScoreStore,
    ttl: int,
    clock: Clock,
) -> CappedRetentionScoreStore:
    return CachedCappedRetentionScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedRetentionScoreQuery:
    """Selects capped retention scores. Empty fields match all."""

    segment: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedRetentionScore) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedRetentionScore]) -> list[CappedRetentionScore]:
        matched: list[CappedRetentionScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_retention_scores(
    store: CappedRetentionScoreStore,
    query: CappedRetentionScoreQuery,
) -> list[CappedRetentionScore]:
    return query.apply(store.list())


class CappedRetentionScoreAdjuster(Protocol):
    """One step of the capped retention score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedRetentionScore, value: float) -> float: ...


@dataclass
class FlaggedCappedRetentionScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedRetentionScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCappedRetentionScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedRetentionScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumCappedRetentionScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedRetentionScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingCappedRetentionScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedRetentionScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CappedRetentionScoreEngine:
    """Runs the capped retention score steps in order and keeps a trace of each."""

    steps: list[CappedRetentionScoreAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedRetentionScore) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedRetentionScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_retention_score_engine(flags: Registry) -> CappedRetentionScoreEngine:
    return CappedRetentionScoreEngine(
        steps=[FlaggedCappedRetentionScoreAdjuster(flags=flags, flag="capped-retention-score-default", percent=-2.0), TieredCappedRetentionScoreAdjuster(bounds=[28.0, 8190.0, 8897.0], rates=[0.99, 1.01, 1.07]), MinimumCappedRetentionScoreAdjuster(minimum=32.8), RoundingCappedRetentionScoreAdjuster(step=0.5)],
        trace=[],
        floor=3.8,
        ceiling=8081.5,
    )


@dataclass
class CappedRetentionScoreView:
    """How screens and exports show a capped retention score."""

    code_text: str
    title_text: str
    created_at_text: str
    sequence: str
    segment: str
    pinned: str
    margin: str
    label: str
    status_label: str


def to_capped_retention_score_view(item: CappedRetentionScore) -> CappedRetentionScoreView:
    return CappedRetentionScoreView(
        code_text=truncate(item.code, 80),
        title_text=item.title,
        created_at_text=str(item.created_at),
        sequence=str(item.sequence),
        segment=truncate(item.segment, 40),
        pinned=f"{item.pinned}",
        margin=format(item.margin, ".2f"),
        label=item.label,
        status_label=f"{item.status}".upper(),
    )


def to_capped_retention_score_views(items: list[CappedRetentionScore]) -> list[CappedRetentionScoreView]:
    views: list[CappedRetentionScoreView] = []
    for item in items:
        views.append(to_capped_retention_score_view(item))
    return views


def sum_capped_retention_score_view(view: CappedRetentionScoreView) -> float:
    parsed_created_at = int(view.created_at_text)
    parsed_sequence = int(view.sequence)
    parsed_margin = float(view.margin)
    return float(parsed_created_at) + float(parsed_sequence) + parsed_margin


def merge_capped_retention_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_capped_retention_score(score: float) -> str:
    """Names the band a capped retention score score falls in."""
    if score < 3.4:
        return "medium"
    if score < 12.3:
        return "ok"
    if score < 47.6:
        return "high"
    if score < 58.4:
        return "watch"
    return "minimal"


def probe_capped_retention_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-retention-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_retention_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.56
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
