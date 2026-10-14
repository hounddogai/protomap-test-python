"""Schema ledgers: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class SchemaLedgerStatus(StrEnum):
    """Where a schema ledger is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class SchemaLedger:
    """The record of a schema ledger and its current status."""

    code: str
    title: str
    limit: int
    minimum: float
    dataset_id: str
    attributes: dict[str, str]
    archived: bool
    status: SchemaLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaLedgerStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: SchemaLedgerStatus) -> bool:
        match self.status:
            case SchemaLedgerStatus.NEW:
                return next_ == SchemaLedgerStatus.QUEUED or next_ == SchemaLedgerStatus.FAILED
            case SchemaLedgerStatus.QUEUED:
                match next_:
                    case SchemaLedgerStatus.DONE:
                        return True
                return False
            case SchemaLedgerStatus.RUNNING:
                match next_:
                    case SchemaLedgerStatus.FAILED:
                        return True
                return False
            case SchemaLedgerStatus.DONE:
                return next_ == SchemaLedgerStatus.FAILED
        return False

    def move_to(self, next_: SchemaLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'schema ledger'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_total(self) -> float:
        return round(self.minimum * float(self.limit), 2)

    def copy(self) -> SchemaLedger:
        return SchemaLedger(
            code=self.code,
            title=self.title,
            limit=self.limit,
            minimum=self.minimum,
            dataset_id=self.dataset_id,
            attributes=self.attributes,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_schema_ledger(code: str, title: str) -> SchemaLedger:
    """Starts a schema ledger in status new."""
    return SchemaLedger(
        code=code,
        title=title,
        limit=0,
        minimum=0.0,
        dataset_id="",
        attributes={},
        archived=False,
        status=SchemaLedgerStatus.NEW,
    )


class SchemaLedgerStore(Protocol):
    """Keeps schema ledgers by code."""

    def find(self, code: str) -> SchemaLedger | None: ...

    def save(self, item: SchemaLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SchemaLedger]: ...


@dataclass
class MemorySchemaLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SchemaLedger]
    order: list[str]

    def find(self, code: str) -> SchemaLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SchemaLedger) -> None:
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

    def list(self) -> list[SchemaLedger]:
        out: list[SchemaLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schema_ledger_store() -> SchemaLedgerStore:
    return MemorySchemaLedgerStore(items={}, order=[])


@dataclass
class CachedSchemaLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySchemaLedgerStore
    entries: dict[str, SchemaLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SchemaLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SchemaLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SchemaLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SchemaLedger]:
        return self.inner.list()


def new_cached_schema_ledger_store(inner: MemorySchemaLedgerStore, ttl: int, clock: Clock) -> SchemaLedgerStore:
    return CachedSchemaLedgerStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SchemaLedgerQuery:
    """Selects schema ledgers. Empty fields match all."""

    title: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: SchemaLedger) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SchemaLedger]) -> list[SchemaLedger]:
        matched: list[SchemaLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schema_ledgers(store: SchemaLedgerStore, query: SchemaLedgerQuery) -> list[SchemaLedger]:
    return query.apply(store.list())


class SchemaLedgerFactor(Protocol):
    """One step of the schema ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SchemaLedger, value: float) -> float: ...


@dataclass
class TieredSchemaLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SchemaLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingSchemaLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SchemaLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SchemaLedgerMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: SchemaLedger, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class PercentSchemaLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SchemaLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleSchemaLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: SchemaLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SchemaLedgerEngine:
    """Runs the schema ledger steps in order and keeps a trace of each."""

    steps: list[SchemaLedgerFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SchemaLedger) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[SchemaLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_schema_ledger_engine() -> SchemaLedgerEngine:
    return SchemaLedgerEngine(
        steps=[TieredSchemaLedgerAdjuster(bounds=[2488.0, 4430.0], rates=[1.01, 0.8]), RoundingSchemaLedgerAdjuster(step=1.0), SchemaLedgerMinimumOffsetAdjuster(weight=0.25), PercentSchemaLedgerAdjuster(percent=9.5), TitleSchemaLedgerAdjuster(factors={"north": 0.75, "west": 1.18, "east": 1.05})],
        trace=[],
        floor=4.4,
        ceiling=28110.0,
    )


def normalize_schema_ledger_code(code: str) -> str:
    """Puts a schema ledger code in its canonical SL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SL-"):
        return clean
    return f"SL-{clean.replace(' ', '-')}"


def schema_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400
