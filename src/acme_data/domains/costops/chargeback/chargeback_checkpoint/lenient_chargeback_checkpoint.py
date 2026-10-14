"""Lenient chargeback checkpoints: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientChargebackCheckpointStatus(StrEnum):
    """Where a lenient chargeback checkpoint is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LenientChargebackCheckpoint:
    """The record of a lenient chargeback checkpoint and its current status."""

    code: str
    title: str
    limit: int
    external_ref: str
    column: str
    minimum: float
    grace_days: int
    status: LenientChargebackCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientChargebackCheckpointStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LenientChargebackCheckpointStatus) -> bool:
        match self.status:
            case LenientChargebackCheckpointStatus.REQUESTED:
                match next_:
                    case LenientChargebackCheckpointStatus.REVOKED:
                        return True
                return False
            case LenientChargebackCheckpointStatus.GRANTED:
                return next_ == LenientChargebackCheckpointStatus.REVOKED or next_ == LenientChargebackCheckpointStatus.EXPIRED
            case LenientChargebackCheckpointStatus.REVOKED:
                match next_:
                    case LenientChargebackCheckpointStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientChargebackCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient chargeback checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_value(self) -> float:
        return round(float(self.limit) - self.minimum, 2)

    def copy(self) -> LenientChargebackCheckpoint:
        return LenientChargebackCheckpoint(
            code=self.code,
            title=self.title,
            limit=self.limit,
            external_ref=self.external_ref,
            column=self.column,
            minimum=self.minimum,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_lenient_chargeback_checkpoint(code: str, title: str) -> LenientChargebackCheckpoint:
    """Starts a lenient chargeback checkpoint in status requested."""
    return LenientChargebackCheckpoint(
        code=code,
        title=title,
        limit=0,
        external_ref="",
        column="",
        minimum=0.0,
        grace_days=0,
        status=LenientChargebackCheckpointStatus.REQUESTED,
    )


class LenientChargebackCheckpointStore(Protocol):
    """Keeps lenient chargeback checkpoints by code."""

    def find(self, code: str) -> LenientChargebackCheckpoint | None: ...

    def save(self, item: LenientChargebackCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientChargebackCheckpoint]: ...


@dataclass
class MemoryLenientChargebackCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientChargebackCheckpoint]
    order: list[str]

    def find(self, code: str) -> LenientChargebackCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientChargebackCheckpoint) -> None:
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

    def list(self) -> list[LenientChargebackCheckpoint]:
        out: list[LenientChargebackCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_chargeback_checkpoint_store() -> LenientChargebackCheckpointStore:
    return MemoryLenientChargebackCheckpointStore(items={}, order=[])


@dataclass
class CachedLenientChargebackCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientChargebackCheckpointStore
    entries: dict[str, LenientChargebackCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientChargebackCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientChargebackCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientChargebackCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientChargebackCheckpoint]:
        return self.inner.list()


def new_cached_lenient_chargeback_checkpoint_store(
    inner: MemoryLenientChargebackCheckpointStore,
    ttl: int,
    clock: Clock,
) -> LenientChargebackCheckpointStore:
    return CachedLenientChargebackCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientChargebackCheckpointQuery:
    """Selects lenient chargeback checkpoints. Empty fields match all."""

    title: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientChargebackCheckpoint) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientChargebackCheckpoint]) -> list[LenientChargebackCheckpoint]:
        matched: list[LenientChargebackCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_chargeback_checkpoints(
    store: LenientChargebackCheckpointStore,
    query: LenientChargebackCheckpointQuery,
) -> list[LenientChargebackCheckpoint]:
    return query.apply(store.list())


class LenientChargebackCheckpointModifier(Protocol):
    """One step of the lenient chargeback checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientChargebackCheckpoint, value: float) -> float: ...


@dataclass
class MinimumLenientChargebackCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientChargebackCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredLenientChargebackCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientChargebackCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingLenientChargebackCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientChargebackCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentLenientChargebackCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientChargebackCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientChargebackCheckpointLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: LenientChargebackCheckpoint, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class LenientChargebackCheckpointEngine:
    """Runs the lenient chargeback checkpoint steps in order and keeps a trace of each."""

    steps: list[LenientChargebackCheckpointModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LenientChargebackCheckpoint) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[LenientChargebackCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_lenient_chargeback_checkpoint_engine() -> LenientChargebackCheckpointEngine:
    return LenientChargebackCheckpointEngine(
        steps=[MinimumLenientChargebackCheckpointAdjuster(minimum=31.8), TieredLenientChargebackCheckpointAdjuster(bounds=[151.0, 5540.0], rates=[0.94, 1.12]), RoundingLenientChargebackCheckpointAdjuster(step=5.0), PercentLenientChargebackCheckpointAdjuster(percent=6.9), LenientChargebackCheckpointLimitOffsetAdjuster(weight=1.27)],
        trace=[],
        floor=3.4,
        ceiling=1118.5,
    )


@dataclass
class LenientChargebackCheckpointReport:
    """Totals of lenient chargeback checkpoints by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_lenient_chargeback_checkpoint_report(
    title: str,
    items: list[LenientChargebackCheckpoint],
    clock: Clock,
) -> LenientChargebackCheckpointReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return LenientChargebackCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_lenient_chargeback_checkpoint_code(code: str) -> str:
    """Puts a lenient chargeback checkpoint code in its canonical LCC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LCC-"):
        return clean
    return f"LCC-{clean.replace(' ', '-')}"


def probe_lenient_chargeback_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-chargeback-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
