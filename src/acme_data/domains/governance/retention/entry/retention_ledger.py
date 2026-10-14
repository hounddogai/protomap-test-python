"""Retention ledgers: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RetentionLedgerStatus(StrEnum):
    """Where a retention ledger is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RetentionLedger:
    """One retention ledger, with what the planners need to act on it."""

    code: str
    name: str
    created_at: int
    null_ratio: float
    ends_at: int
    budget: float
    category: str
    rate: float
    timezone: str
    amount: float
    sequence: int
    status: RetentionLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionLedgerStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RetentionLedgerStatus) -> bool:
        match self.status:
            case RetentionLedgerStatus.DRAFT:
                return next_ == RetentionLedgerStatus.PENDING
            case RetentionLedgerStatus.PENDING:
                match next_:
                    case RetentionLedgerStatus.ACTIVE:
                        return True
                return False
            case RetentionLedgerStatus.ACTIVE:
                return next_ == RetentionLedgerStatus.SUSPENDED or next_ == RetentionLedgerStatus.CLOSED
            case RetentionLedgerStatus.SUSPENDED:
                return next_ == RetentionLedgerStatus.CLOSED
        return False

    def move_to(self, next_: RetentionLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_volume(self) -> float:
        return round(float(self.sequence) * float(self.created_at), 2)

    def copy(self) -> RetentionLedger:
        return RetentionLedger(
            code=self.code,
            name=self.name,
            created_at=self.created_at,
            null_ratio=self.null_ratio,
            ends_at=self.ends_at,
            budget=self.budget,
            category=self.category,
            rate=self.rate,
            timezone=self.timezone,
            amount=self.amount,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_retention_ledger(code: str, name: str) -> RetentionLedger:
    """Starts a retention ledger in status draft."""
    return RetentionLedger(
        code=code,
        name=name,
        created_at=0,
        null_ratio=0.0,
        ends_at=0,
        budget=0.0,
        category="",
        rate=0.0,
        timezone="",
        amount=0.0,
        sequence=0,
        status=RetentionLedgerStatus.DRAFT,
    )


class RetentionLedgerRule(Protocol):
    """A rule a retention ledger must pass. Check returns its problems, or none."""

    def check(self, item: RetentionLedger) -> list[str]: ...


@dataclass
class RetentionLedgerCategoryLengthRule:
    max_length: int

    def check(self, item: RetentionLedger) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionLedgerCodeLengthRule:
    max_length: int

    def check(self, item: RetentionLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionLedgerNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: RetentionLedger) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class RetentionLedgerRequiredCodeRule:
    message: str

    def check(self, item: RetentionLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionLedgerCodePrefixRule:
    prefix: str

    def check(self, item: RetentionLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RetentionLedgerCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: RetentionLedger) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class RetentionLedgerValidator:
    """Runs every rule of a retention ledger."""

    rules: list[RetentionLedgerRule]

    def validate(self, item: RetentionLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RetentionLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RetentionLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_retention_ledger_validator() -> RetentionLedgerValidator:
    return RetentionLedgerValidator(
        rules=[RetentionLedgerCategoryLengthRule(max_length=1000), RetentionLedgerCodeLengthRule(max_length=3600), RetentionLedgerNullRatioRangeRule(min=1.0, max=3086.0), RetentionLedgerRequiredCodeRule(message="retention ledger needs a value"), RetentionLedgerCodePrefixRule(prefix="X"), RetentionLedgerCreatedAtRangeRule(min=32, max=3600)],
    )


class RetentionLedgerStore(Protocol):
    """Keeps retention ledgers by code."""

    def find(self, code: str) -> RetentionLedger | None: ...

    def save(self, item: RetentionLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RetentionLedger]: ...


@dataclass
class MemoryRetentionLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RetentionLedger]
    order: list[str]

    def find(self, code: str) -> RetentionLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RetentionLedger) -> None:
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

    def list(self) -> list[RetentionLedger]:
        out: list[RetentionLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_retention_ledger_store() -> RetentionLedgerStore:
    return MemoryRetentionLedgerStore(items={}, order=[])


@dataclass
class CachedRetentionLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRetentionLedgerStore
    entries: dict[str, RetentionLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RetentionLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RetentionLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RetentionLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RetentionLedger]:
        return self.inner.list()


def new_cached_retention_ledger_store(
    inner: MemoryRetentionLedgerStore,
    ttl: int,
    clock: Clock,
) -> RetentionLedgerStore:
    return CachedRetentionLedgerStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RetentionLedgerQuery:
    """Selects retention ledgers. Empty fields match all."""

    category: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: RetentionLedger) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RetentionLedger]) -> list[RetentionLedger]:
        matched: list[RetentionLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_retention_ledgers(store: RetentionLedgerStore, query: RetentionLedgerQuery) -> list[RetentionLedger]:
    return query.apply(store.list())


class RetentionLedgerStep(Protocol):
    """One step of the retention ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RetentionLedger, value: float) -> float: ...


@dataclass
class PercentRetentionLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RetentionLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedRetentionLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RetentionLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRetentionLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RetentionLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RetentionLedgerEngine:
    """Runs the retention ledger steps in order and keeps a trace of each."""

    steps: list[RetentionLedgerStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RetentionLedger) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[RetentionLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_retention_ledger_engine(flags: Registry) -> RetentionLedgerEngine:
    return RetentionLedgerEngine(
        steps=[PercentRetentionLedgerAdjuster(percent=-17.2), FlaggedRetentionLedgerAdjuster(flags=flags, flag="retention-ledger-global", percent=-4.0), RoundingRetentionLedgerAdjuster(step=0.05)],
        trace=[],
        floor=4.8,
        ceiling=68277.6,
    )


@dataclass
class RetentionLedgerReport:
    """Totals of retention ledgers by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_retention_ledger_report(title: str, items: list[RetentionLedger], clock: Clock) -> RetentionLedgerReport:
    groups: dict[str, list[RetentionLedger]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RetentionLedger] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return RetentionLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RetentionLedgerDesk:
    """Moves retention ledgers through their life cycle and keeps a journal of what it did."""

    store: RetentionLedgerStore
    validator: RetentionLedgerValidator
    clock: Clock
    journal: list[str]
    engine: RetentionLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(RetentionLedgerStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RetentionLedgerStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention ledger {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_retention_ledger_desk(store: RetentionLedgerStore, clock: Clock, flags: Registry) -> RetentionLedgerDesk:
    return RetentionLedgerDesk(
        store=store,
        validator=default_retention_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_retention_ledger_engine(flags),
    )


def classify_retention_ledger(score: float) -> str:
    """Names the band a retention ledger score falls in."""
    if score < 23.4:
        return "elevated"
    if score < 42.4:
        return "low"
    if score < 53.8:
        return "medium"
    if score < 94.6:
        return "high"
    return "ok"


def merge_retention_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
