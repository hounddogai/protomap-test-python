"""Chargeback scores: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ChargebackScoreStatus(StrEnum):
    """Where a chargeback score is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ChargebackScore:
    """A chargeback score as the chargeback team keeps it."""

    code: str
    name: str
    quantity: int
    schema_version: int
    watermark: int
    minimum: float
    status: ChargebackScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackScoreStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ChargebackScoreStatus) -> bool:
        match self.status:
            case ChargebackScoreStatus.IDLE:
                return next_ == ChargebackScoreStatus.READY
            case ChargebackScoreStatus.WARMING:
                return next_ == ChargebackScoreStatus.DRAINING or next_ == ChargebackScoreStatus.STOPPED
            case ChargebackScoreStatus.READY:
                match next_:
                    case ChargebackScoreStatus.DRAINING:
                        return True
                return False
            case ChargebackScoreStatus.DRAINING:
                match next_:
                    case ChargebackScoreStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ChargebackScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_load(self) -> float:
        return round(float(self.watermark) * float(self.quantity), 2)

    def copy(self) -> ChargebackScore:
        return ChargebackScore(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            schema_version=self.schema_version,
            watermark=self.watermark,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_chargeback_score(code: str, name: str) -> ChargebackScore:
    """Starts a chargeback score in status idle."""
    return ChargebackScore(
        code=code,
        name=name,
        quantity=0,
        schema_version=0,
        watermark=0,
        minimum=0.0,
        status=ChargebackScoreStatus.IDLE,
    )


class ChargebackScoreStore(Protocol):
    """Keeps chargeback scores by code."""

    def find(self, code: str) -> ChargebackScore | None: ...

    def save(self, item: ChargebackScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ChargebackScore]: ...


@dataclass
class MemoryChargebackScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ChargebackScore]
    order: list[str]

    def find(self, code: str) -> ChargebackScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ChargebackScore) -> None:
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

    def list(self) -> list[ChargebackScore]:
        out: list[ChargebackScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_chargeback_score_store() -> ChargebackScoreStore:
    return MemoryChargebackScoreStore(items={}, order=[])


@dataclass
class CachedChargebackScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryChargebackScoreStore
    entries: dict[str, ChargebackScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ChargebackScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ChargebackScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ChargebackScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ChargebackScore]:
        return self.inner.list()


def new_cached_chargeback_score_store(
    inner: MemoryChargebackScoreStore,
    ttl: int,
    clock: Clock,
) -> ChargebackScoreStore:
    return CachedChargebackScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ChargebackScoreQuery:
    """Selects chargeback scores. Empty fields match all."""

    name: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ChargebackScore) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ChargebackScore]) -> list[ChargebackScore]:
        matched: list[ChargebackScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_chargeback_scores(store: ChargebackScoreStore, query: ChargebackScoreQuery) -> list[ChargebackScore]:
    return query.apply(store.list())


class ChargebackScoreAdjuster(Protocol):
    """One step of the chargeback score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ChargebackScore, value: float) -> float: ...


@dataclass
class RoundingChargebackScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ChargebackScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapChargebackScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ChargebackScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedChargebackScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ChargebackScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentChargebackScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ChargebackScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChargebackScoreQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: ChargebackScore, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class ChargebackScoreEngine:
    """Runs the chargeback score steps in order and keeps a trace of each."""

    steps: list[ChargebackScoreAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ChargebackScore) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[ChargebackScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_chargeback_score_engine(flags: Registry) -> ChargebackScoreEngine:
    return ChargebackScoreEngine(
        steps=[RoundingChargebackScoreAdjuster(step=1.0), CapChargebackScoreAdjuster(cap=16490.0), FlaggedChargebackScoreAdjuster(flags=flags, flag="chargeback-score-manual", percent=-4.4), PercentChargebackScoreAdjuster(percent=22.4), ChargebackScoreQuantityOffsetAdjuster(weight=1.36)],
        trace=[],
        floor=4.0,
        ceiling=29321.0,
    )


@dataclass
class ChargebackScoreReport:
    """Totals of chargeback scores by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_chargeback_score_report(title: str, items: list[ChargebackScore], clock: Clock) -> ChargebackScoreReport:
    groups: dict[str, list[ChargebackScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ChargebackScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return ChargebackScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_chargeback_score(score: float) -> str:
    """Names the band a chargeback score score falls in."""
    if score < 3.1:
        return "elevated"
    if score < 36.1:
        return "ok"
    if score < 49.1:
        return "watch"
    if score < 89.9:
        return "high"
    return "medium"


def chargeback_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.65
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
