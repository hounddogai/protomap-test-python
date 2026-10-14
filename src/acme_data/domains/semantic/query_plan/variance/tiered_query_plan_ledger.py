"""Tiered query plan ledgers: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class TieredQueryPlanLedgerStatus(StrEnum):
    """Where a tiered query plan ledger is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TieredQueryPlanLedger:
    """The record of a tiered query plan ledger and its current status."""

    code: str
    label: str
    region: str
    minimum: float
    reviewer: str
    duration_minutes: int
    country: str
    name: str
    status: TieredQueryPlanLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredQueryPlanLedgerStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TieredQueryPlanLedgerStatus) -> bool:
        match self.status:
            case TieredQueryPlanLedgerStatus.PLANNED:
                match next_:
                    case TieredQueryPlanLedgerStatus.CANCELLED:
                        return True
                return False
            case TieredQueryPlanLedgerStatus.SCHEDULED:
                return next_ == TieredQueryPlanLedgerStatus.COMPLETED
            case TieredQueryPlanLedgerStatus.IN_PROGRESS:
                match next_:
                    case TieredQueryPlanLedgerStatus.COMPLETED:
                        return True
                return False
            case TieredQueryPlanLedgerStatus.COMPLETED:
                return next_ == TieredQueryPlanLedgerStatus.CANCELLED
        return False

    def move_to(self, next_: TieredQueryPlanLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered query plan ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_total(self) -> float:
        return round(float(self.duration_minutes) + self.minimum, 2)

    def copy(self) -> TieredQueryPlanLedger:
        return TieredQueryPlanLedger(
            code=self.code,
            label=self.label,
            region=self.region,
            minimum=self.minimum,
            reviewer=self.reviewer,
            duration_minutes=self.duration_minutes,
            country=self.country,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_tiered_query_plan_ledger(code: str, label: str) -> TieredQueryPlanLedger:
    """Starts a tiered query plan ledger in status planned."""
    return TieredQueryPlanLedger(
        code=code,
        label=label,
        region="",
        minimum=0.0,
        reviewer="",
        duration_minutes=0,
        country="",
        name="",
        status=TieredQueryPlanLedgerStatus.PLANNED,
    )


class TieredQueryPlanLedgerRule(Protocol):
    """A rule a tiered query plan ledger must pass. Check returns its problems, or none."""

    def check(self, item: TieredQueryPlanLedger) -> list[str]: ...


@dataclass
class TieredQueryPlanLedgerMinimumRangeRule:
    min: float
    max: float

    def check(self, item: TieredQueryPlanLedger) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredQueryPlanLedgerCodeLengthRule:
    max_length: int

    def check(self, item: TieredQueryPlanLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredQueryPlanLedgerCodePrefixRule:
    prefix: str

    def check(self, item: TieredQueryPlanLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredQueryPlanLedgerValidator:
    """Runs every rule of a tiered query plan ledger."""

    rules: list[TieredQueryPlanLedgerRule]

    def validate(self, item: TieredQueryPlanLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredQueryPlanLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredQueryPlanLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_query_plan_ledger_validator() -> TieredQueryPlanLedgerValidator:
    return TieredQueryPlanLedgerValidator(
        rules=[TieredQueryPlanLedgerMinimumRangeRule(min=3.8, max=1594.6), TieredQueryPlanLedgerCodeLengthRule(max_length=16), TieredQueryPlanLedgerCodePrefixRule(prefix="ACM")],
    )


class TieredQueryPlanLedgerStore(Protocol):
    """Keeps tiered query plan ledgers by code."""

    def find(self, code: str) -> TieredQueryPlanLedger | None: ...

    def save(self, item: TieredQueryPlanLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredQueryPlanLedger]: ...


@dataclass
class MemoryTieredQueryPlanLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredQueryPlanLedger]
    order: list[str]

    def find(self, code: str) -> TieredQueryPlanLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredQueryPlanLedger) -> None:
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

    def list(self) -> list[TieredQueryPlanLedger]:
        out: list[TieredQueryPlanLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_query_plan_ledger_store() -> TieredQueryPlanLedgerStore:
    return MemoryTieredQueryPlanLedgerStore(items={}, order=[])


@dataclass
class CachedTieredQueryPlanLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredQueryPlanLedgerStore
    entries: dict[str, TieredQueryPlanLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredQueryPlanLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredQueryPlanLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredQueryPlanLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredQueryPlanLedger]:
        return self.inner.list()


def new_cached_tiered_query_plan_ledger_store(
    inner: MemoryTieredQueryPlanLedgerStore,
    ttl: int,
    clock: Clock,
) -> TieredQueryPlanLedgerStore:
    return CachedTieredQueryPlanLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredQueryPlanLedgerQuery:
    """Selects tiered query plan ledgers. Empty fields match all."""

    region: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredQueryPlanLedger) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredQueryPlanLedger]) -> list[TieredQueryPlanLedger]:
        matched: list[TieredQueryPlanLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_query_plan_ledgers(
    store: TieredQueryPlanLedgerStore,
    query: TieredQueryPlanLedgerQuery,
) -> list[TieredQueryPlanLedger]:
    return query.apply(store.list())


@dataclass
class TieredQueryPlanLedgerDesk:
    """Moves tiered query plan ledgers through their life cycle and keeps a journal of what it did."""

    store: TieredQueryPlanLedgerStore
    validator: TieredQueryPlanLedgerValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered query plan ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredQueryPlanLedgerStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered query plan ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredQueryPlanLedgerStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_tiered_query_plan_ledger_desk(store: TieredQueryPlanLedgerStore, clock: Clock) -> TieredQueryPlanLedgerDesk:
    return TieredQueryPlanLedgerDesk(
        store=store,
        validator=default_tiered_query_plan_ledger_validator(),
        clock=clock,
        journal=[],
    )


def classify_tiered_query_plan_ledger(score: float) -> str:
    """Names the band a tiered query plan ledger score falls in."""
    if score < 13.5:
        return "critical"
    if score < 60.0:
        return "medium"
    if score < 69.8:
        return "elevated"
    if score < 83.9:
        return "ok"
    return "watch"


def normalize_tiered_query_plan_ledger_code(code: str) -> str:
    """Puts a tiered query plan ledger code in its canonical TQPL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TQPL-"):
        return clean
    return f"TQPL-{clean.replace(' ', '-')}"


def tiered_query_plan_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.21
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
