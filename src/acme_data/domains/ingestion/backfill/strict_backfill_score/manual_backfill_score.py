"""Manual backfill scores: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ManualBackfillScoreStatus(StrEnum):
    """Where a manual backfill score is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualBackfillScore:
    """One manual backfill score, with what the planners need to act on it."""

    code: str
    name: str
    retries: int
    watermark: int
    timezone: str
    status: ManualBackfillScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualBackfillScoreStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualBackfillScoreStatus) -> bool:
        match self.status:
            case ManualBackfillScoreStatus.NEW:
                match next_:
                    case ManualBackfillScoreStatus.DONE:
                        return True
                return False
            case ManualBackfillScoreStatus.QUEUED:
                return next_ == ManualBackfillScoreStatus.RUNNING or next_ == ManualBackfillScoreStatus.DONE
            case ManualBackfillScoreStatus.RUNNING:
                match next_:
                    case ManualBackfillScoreStatus.FAILED:
                        return True
                return False
            case ManualBackfillScoreStatus.DONE:
                return next_ == ManualBackfillScoreStatus.FAILED
        return False

    def move_to(self, next_: ManualBackfillScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual backfill score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'manual backfill score'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.watermark) * float(self.retries), 2)

    def copy(self) -> ManualBackfillScore:
        return ManualBackfillScore(
            code=self.code,
            name=self.name,
            retries=self.retries,
            watermark=self.watermark,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_backfill_score(code: str, name: str) -> ManualBackfillScore:
    """Starts a manual backfill score in status new."""
    return ManualBackfillScore(
        code=code,
        name=name,
        retries=0,
        watermark=0,
        timezone="",
        status=ManualBackfillScoreStatus.NEW,
    )


class ManualBackfillScoreStore(Protocol):
    """Keeps manual backfill scores by code."""

    def find(self, code: str) -> ManualBackfillScore | None: ...

    def save(self, item: ManualBackfillScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualBackfillScore]: ...


@dataclass
class MemoryManualBackfillScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualBackfillScore]
    order: list[str]

    def find(self, code: str) -> ManualBackfillScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualBackfillScore) -> None:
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

    def list(self) -> list[ManualBackfillScore]:
        out: list[ManualBackfillScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_backfill_score_store() -> ManualBackfillScoreStore:
    return MemoryManualBackfillScoreStore(items={}, order=[])


@dataclass
class CachedManualBackfillScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualBackfillScoreStore
    entries: dict[str, ManualBackfillScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualBackfillScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualBackfillScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualBackfillScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualBackfillScore]:
        return self.inner.list()


def new_cached_manual_backfill_score_store(
    inner: MemoryManualBackfillScoreStore,
    ttl: int,
    clock: Clock,
) -> ManualBackfillScoreStore:
    return CachedManualBackfillScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualBackfillScoreQuery:
    """Selects manual backfill scores. Empty fields match all."""

    name: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualBackfillScore) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualBackfillScore]) -> list[ManualBackfillScore]:
        matched: list[ManualBackfillScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_backfill_scores(
    store: ManualBackfillScoreStore,
    query: ManualBackfillScoreQuery,
) -> list[ManualBackfillScore]:
    return query.apply(store.list())


class ManualBackfillScoreModifier(Protocol):
    """One step of the manual backfill score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualBackfillScore, value: float) -> float: ...


@dataclass
class RoundingManualBackfillScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualBackfillScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapManualBackfillScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualBackfillScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameManualBackfillScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ManualBackfillScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ManualBackfillScoreEngine:
    """Runs the manual backfill score steps in order and keeps a trace of each."""

    steps: list[ManualBackfillScoreModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualBackfillScore) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[ManualBackfillScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_backfill_score_engine() -> ManualBackfillScoreEngine:
    return ManualBackfillScoreEngine(
        steps=[RoundingManualBackfillScoreAdjuster(step=5.0), CapManualBackfillScoreAdjuster(cap=24584.0), NameManualBackfillScoreAdjuster(factors={"retail": 1.35, "online": 0.97})],
        trace=[],
        floor=3.0,
        ceiling=59399.6,
    )


def manual_backfill_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 7850.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 7850.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_manual_backfill_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
