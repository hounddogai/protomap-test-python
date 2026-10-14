"""Consumer lag ledgers: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ConsumerLagLedgerStatus(StrEnum):
    """Where a consumer lag ledger is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ConsumerLagLedger:
    """One consumer lag ledger, with what the planners need to act on it."""

    code: str
    name: str
    priority: int
    partition: str
    archived: bool
    starts_at: int
    cost: float
    batch_size: int
    maximum: float
    status: ConsumerLagLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagLedgerStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagLedgerStatus) -> bool:
        match self.status:
            case ConsumerLagLedgerStatus.REQUESTED:
                match next_:
                    case ConsumerLagLedgerStatus.GRANTED:
                        return True
                return False
            case ConsumerLagLedgerStatus.GRANTED:
                return next_ == ConsumerLagLedgerStatus.REVOKED or next_ == ConsumerLagLedgerStatus.EXPIRED
            case ConsumerLagLedgerStatus.REVOKED:
                match next_:
                    case ConsumerLagLedgerStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsumerLagLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_load(self) -> float:
        return round(self.cost - float(self.batch_size), 2)

    def copy(self) -> ConsumerLagLedger:
        return ConsumerLagLedger(
            code=self.code,
            name=self.name,
            priority=self.priority,
            partition=self.partition,
            archived=self.archived,
            starts_at=self.starts_at,
            cost=self.cost,
            batch_size=self.batch_size,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_consumer_lag_ledger(code: str, name: str) -> ConsumerLagLedger:
    """Starts a consumer lag ledger in status requested."""
    return ConsumerLagLedger(
        code=code,
        name=name,
        priority=0,
        partition="",
        archived=False,
        starts_at=0,
        cost=0.0,
        batch_size=0,
        maximum=0.0,
        status=ConsumerLagLedgerStatus.REQUESTED,
    )


class ConsumerLagLedgerRule(Protocol):
    """A rule a consumer lag ledger must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagLedger) -> list[str]: ...


@dataclass
class ConsumerLagLedgerNameLengthRule:
    max_length: int

    def check(self, item: ConsumerLagLedger) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagLedgerRequiredPartitionRule:
    message: str

    def check(self, item: ConsumerLagLedger) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagLedgerBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: ConsumerLagLedger) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class ConsumerLagLedgerArchivedGuardRule:
    limit: int

    def check(self, item: ConsumerLagLedger) -> list[str]:
        if item.archived and item.priority > self.limit:
            return [f"priority {item.priority} exceeds {self.limit} while archived"]
        return []


@dataclass
class ConsumerLagLedgerPartitionLengthRule:
    max_length: int

    def check(self, item: ConsumerLagLedger) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagLedgerRequiredCodeRule:
    message: str

    def check(self, item: ConsumerLagLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagLedgerValidator:
    """Runs every rule of a consumer lag ledger."""

    rules: list[ConsumerLagLedgerRule]

    def validate(self, item: ConsumerLagLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsumerLagLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_ledger_validator() -> ConsumerLagLedgerValidator:
    return ConsumerLagLedgerValidator(
        rules=[ConsumerLagLedgerNameLengthRule(max_length=32), ConsumerLagLedgerRequiredPartitionRule(message="consumer lag ledger needs a value"), ConsumerLagLedgerBatchSizeRangeRule(min=1000, max=3600), ConsumerLagLedgerArchivedGuardRule(limit=64), ConsumerLagLedgerPartitionLengthRule(max_length=255), ConsumerLagLedgerRequiredCodeRule(message="consumer lag ledger needs an entry")],
    )


class ConsumerLagLedgerStore(Protocol):
    """Keeps consumer lag ledgers by code."""

    def find(self, code: str) -> ConsumerLagLedger | None: ...

    def save(self, item: ConsumerLagLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsumerLagLedger]: ...


@dataclass
class MemoryConsumerLagLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsumerLagLedger]
    order: list[str]

    def find(self, code: str) -> ConsumerLagLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsumerLagLedger) -> None:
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

    def list(self) -> list[ConsumerLagLedger]:
        out: list[ConsumerLagLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consumer_lag_ledger_store() -> ConsumerLagLedgerStore:
    return MemoryConsumerLagLedgerStore(items={}, order=[])


@dataclass
class CachedConsumerLagLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsumerLagLedgerStore
    entries: dict[str, ConsumerLagLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsumerLagLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsumerLagLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsumerLagLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsumerLagLedger]:
        return self.inner.list()


def new_cached_consumer_lag_ledger_store(
    inner: MemoryConsumerLagLedgerStore,
    ttl: int,
    clock: Clock,
) -> ConsumerLagLedgerStore:
    return CachedConsumerLagLedgerStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsumerLagLedgerQuery:
    """Selects consumer lag ledgers. Empty fields match all."""

    name: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsumerLagLedger) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsumerLagLedger]) -> list[ConsumerLagLedger]:
        matched: list[ConsumerLagLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consumer_lag_ledgers(
    store: ConsumerLagLedgerStore,
    query: ConsumerLagLedgerQuery,
) -> list[ConsumerLagLedger]:
    return query.apply(store.list())


class ConsumerLagLedgerFactor(Protocol):
    """One step of the consumer lag ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsumerLagLedger, value: float) -> float: ...


@dataclass
class FlaggedConsumerLagLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConsumerLagLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredConsumerLagLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConsumerLagLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameConsumerLagLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ConsumerLagLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ConsumerLagLedgerEngine:
    """Runs the consumer lag ledger steps in order and keeps a trace of each."""

    steps: list[ConsumerLagLedgerFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ConsumerLagLedger) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConsumerLagLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_consumer_lag_ledger_engine(flags: Registry) -> ConsumerLagLedgerEngine:
    return ConsumerLagLedgerEngine(
        steps=[FlaggedConsumerLagLedgerAdjuster(flags=flags, flag="consumer-lag-ledger-strict", percent=-2.3), TieredConsumerLagLedgerAdjuster(bounds=[492.0, 1087.0], rates=[0.9, 1.13]), NameConsumerLagLedgerAdjuster(factors={"online": 0.83, "west": 1.16})],
        trace=[],
        floor=3.3,
        ceiling=79539.9,
    )


@dataclass
class ConsumerLagLedgerView:
    """How screens and exports show a consumer lag ledger."""

    code_text: str
    name: str
    priority: str
    partition: str
    archived: str
    starts_at: str
    cost_text: str
    batch_size: str
    maximum: str
    status_label: str


def to_consumer_lag_ledger_view(item: ConsumerLagLedger) -> ConsumerLagLedgerView:
    return ConsumerLagLedgerView(
        code_text=truncate(item.code, 120),
        name=item.name,
        priority=str(item.priority),
        partition=truncate(item.partition, 64),
        archived=f"{item.archived}",
        starts_at=str(item.starts_at),
        cost_text=format(item.cost, ".2f"),
        batch_size=str(item.batch_size),
        maximum=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_consumer_lag_ledger_views(items: list[ConsumerLagLedger]) -> list[ConsumerLagLedgerView]:
    views: list[ConsumerLagLedgerView] = []
    for item in items:
        views.append(to_consumer_lag_ledger_view(item))
    return views


def sum_consumer_lag_ledger_view(view: ConsumerLagLedgerView) -> float:
    parsed_priority = int(view.priority)
    parsed_starts_at = int(view.starts_at)
    parsed_cost = float(view.cost_text)
    return float(parsed_priority) + float(parsed_starts_at) + parsed_cost


@dataclass
class ConsumerLagLedgerReport:
    """Totals of consumer lag ledgers by name."""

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


def build_consumer_lag_ledger_report(
    title: str,
    items: list[ConsumerLagLedger],
    clock: Clock,
) -> ConsumerLagLedgerReport:
    groups: dict[str, list[ConsumerLagLedger]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ConsumerLagLedger] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return ConsumerLagLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ConsumerLagLedgerCoordinator:
    """Moves consumer lag ledgers through their life cycle and keeps a journal of what it did."""

    store: ConsumerLagLedgerStore
    validator: ConsumerLagLedgerValidator
    clock: Clock
    journal: list[str]
    engine: ConsumerLagLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsumerLagLedgerStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsumerLagLedgerStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag ledger {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_consumer_lag_ledger_coordinator(
    store: ConsumerLagLedgerStore,
    clock: Clock,
    flags: Registry,
) -> ConsumerLagLedgerCoordinator:
    return ConsumerLagLedgerCoordinator(
        store=store,
        validator=default_consumer_lag_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_consumer_lag_ledger_engine(flags),
    )


def consumer_lag_ledger_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def consumer_lag_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.26
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_consumer_lag_ledger_code(code: str) -> str:
    """Puts a consumer lag ledger code in its canonical CLL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CLL-"):
        return clean
    return f"CLL-{clean.replace(' ', '-')}"


def classify_consumer_lag_ledger(score: float) -> str:
    """Names the band a consumer lag ledger score falls in."""
    if score < 17.6:
        return "minimal"
    if score < 35.0:
        return "watch"
    if score < 79.4:
        return "critical"
    return "elevated"
