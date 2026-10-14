"""Quarantine ledgers: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class QuarantineLedgerStatus(StrEnum):
    """Where a quarantine ledger is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class QuarantineLedger:
    """The record of a quarantine ledger and its current status."""

    code: str
    label: str
    margin: float
    summary: str
    checksum: str
    source: str
    status: QuarantineLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineLedgerStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: QuarantineLedgerStatus) -> bool:
        match self.status:
            case QuarantineLedgerStatus.NEW:
                return next_ == QuarantineLedgerStatus.DONE
            case QuarantineLedgerStatus.QUEUED:
                match next_:
                    case QuarantineLedgerStatus.RUNNING | QuarantineLedgerStatus.FAILED:
                        return True
                return False
            case QuarantineLedgerStatus.RUNNING:
                match next_:
                    case QuarantineLedgerStatus.FAILED:
                        return True
                return False
            case QuarantineLedgerStatus.DONE:
                return next_ == QuarantineLedgerStatus.FAILED
        return False

    def move_to(self, next_: QuarantineLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'quarantine ledger'} {self.code}"

    def measured_value(self) -> float:
        return self.margin

    def copy(self) -> QuarantineLedger:
        return QuarantineLedger(
            code=self.code,
            label=self.label,
            margin=self.margin,
            summary=self.summary,
            checksum=self.checksum,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_quarantine_ledger(code: str, label: str) -> QuarantineLedger:
    """Starts a quarantine ledger in status new."""
    return QuarantineLedger(
        code=code,
        label=label,
        margin=0.0,
        summary="",
        checksum="",
        source="",
        status=QuarantineLedgerStatus.NEW,
    )


class QuarantineLedgerStore(Protocol):
    """Keeps quarantine ledgers by code."""

    def find(self, code: str) -> QuarantineLedger | None: ...

    def save(self, item: QuarantineLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QuarantineLedger]: ...


@dataclass
class MemoryQuarantineLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QuarantineLedger]
    order: list[str]

    def find(self, code: str) -> QuarantineLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QuarantineLedger) -> None:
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

    def list(self) -> list[QuarantineLedger]:
        out: list[QuarantineLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_quarantine_ledger_store() -> QuarantineLedgerStore:
    return MemoryQuarantineLedgerStore(items={}, order=[])


@dataclass
class CachedQuarantineLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQuarantineLedgerStore
    entries: dict[str, QuarantineLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QuarantineLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QuarantineLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QuarantineLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QuarantineLedger]:
        return self.inner.list()


def new_cached_quarantine_ledger_store(
    inner: MemoryQuarantineLedgerStore,
    ttl: int,
    clock: Clock,
) -> QuarantineLedgerStore:
    return CachedQuarantineLedgerStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QuarantineLedgerQuery:
    """Selects quarantine ledgers. Empty fields match all."""

    source: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: QuarantineLedger) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QuarantineLedger]) -> list[QuarantineLedger]:
        matched: list[QuarantineLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_quarantine_ledgers(store: QuarantineLedgerStore, query: QuarantineLedgerQuery) -> list[QuarantineLedger]:
    return query.apply(store.list())


class QuarantineLedgerFactor(Protocol):
    """One step of the quarantine ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QuarantineLedger, value: float) -> float: ...


@dataclass
class RoundingQuarantineLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QuarantineLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentQuarantineLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QuarantineLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourceQuarantineLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: QuarantineLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedQuarantineLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QuarantineLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class QuarantineLedgerEngine:
    """Runs the quarantine ledger steps in order and keeps a trace of each."""

    steps: list[QuarantineLedgerFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: QuarantineLedger) -> float:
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

    def evaluate_all(self, items: list[QuarantineLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_quarantine_ledger_engine(flags: Registry) -> QuarantineLedgerEngine:
    return QuarantineLedgerEngine(
        steps=[RoundingQuarantineLedgerAdjuster(step=0.25), PercentQuarantineLedgerAdjuster(percent=7.4), SourceQuarantineLedgerAdjuster(factors={"east": 1.32}), FlaggedQuarantineLedgerAdjuster(flags=flags, flag="quarantine-ledger-seasonal", percent=4.2)],
        trace=[],
        floor=2.1,
        ceiling=9744.7,
    )


@dataclass
class QuarantineLedgerReport:
    """Totals of quarantine ledgers by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_quarantine_ledger_report(
    title: str,
    items: list[QuarantineLedger],
    clock: Clock,
) -> QuarantineLedgerReport:
    groups: dict[str, list[QuarantineLedger]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[QuarantineLedger] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return QuarantineLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_quarantine_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("quarantine-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def quarantine_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 50503.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 50503.0:
            break
        spent += amount
        accepted += 1
    return accepted


def quarantine_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.83
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_quarantine_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
