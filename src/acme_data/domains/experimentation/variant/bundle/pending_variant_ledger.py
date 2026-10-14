"""Pending variant ledgers: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class PendingVariantLedgerStatus(StrEnum):
    """Where a pending variant ledger is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PendingVariantLedger:
    """A pending variant ledger. Its code is unique within a tenant."""

    code: str
    title: str
    priority: int
    attributes: dict[str, str]
    bytes_scanned: int
    rate: float
    name: str
    threshold: float
    watermark: int
    retries: int
    notes: str
    status: PendingVariantLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingVariantLedgerStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PendingVariantLedgerStatus) -> bool:
        match self.status:
            case PendingVariantLedgerStatus.CREATED:
                match next_:
                    case PendingVariantLedgerStatus.VALIDATED | PendingVariantLedgerStatus.PUBLISHED:
                        return True
                return False
            case PendingVariantLedgerStatus.VALIDATED:
                match next_:
                    case PendingVariantLedgerStatus.PUBLISHED:
                        return True
                return False
            case PendingVariantLedgerStatus.PUBLISHED:
                match next_:
                    case PendingVariantLedgerStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingVariantLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending variant ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_total(self) -> float:
        return round(self.threshold * float(self.bytes_scanned), 2)

    def copy(self) -> PendingVariantLedger:
        return PendingVariantLedger(
            code=self.code,
            title=self.title,
            priority=self.priority,
            attributes=self.attributes,
            bytes_scanned=self.bytes_scanned,
            rate=self.rate,
            name=self.name,
            threshold=self.threshold,
            watermark=self.watermark,
            retries=self.retries,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_variant_ledger(code: str, title: str) -> PendingVariantLedger:
    """Starts a pending variant ledger in status created."""
    return PendingVariantLedger(
        code=code,
        title=title,
        priority=0,
        attributes={},
        bytes_scanned=0,
        rate=0.0,
        name="",
        threshold=0.0,
        watermark=0,
        retries=0,
        notes="",
        status=PendingVariantLedgerStatus.CREATED,
    )


class PendingVariantLedgerRule(Protocol):
    """A rule a pending variant ledger must pass. Check returns its problems, or none."""

    def check(self, item: PendingVariantLedger) -> list[str]: ...


@dataclass
class PendingVariantLedgerRequiredTitleRule:
    message: str

    def check(self, item: PendingVariantLedger) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingVariantLedgerRequiredNameRule:
    message: str

    def check(self, item: PendingVariantLedger) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingVariantLedgerBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: PendingVariantLedger) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class PendingVariantLedgerValidator:
    """Runs every rule of a pending variant ledger."""

    rules: list[PendingVariantLedgerRule]

    def validate(self, item: PendingVariantLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingVariantLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingVariantLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_variant_ledger_validator() -> PendingVariantLedgerValidator:
    return PendingVariantLedgerValidator(
        rules=[PendingVariantLedgerRequiredTitleRule(message="pending variant ledger needs this field"), PendingVariantLedgerRequiredNameRule(message="pending variant ledger needs an entry"), PendingVariantLedgerBytesScannedRangeRule(min=16, max=86400)],
    )


class PendingVariantLedgerStore(Protocol):
    """Keeps pending variant ledgers by code."""

    def find(self, code: str) -> PendingVariantLedger | None: ...

    def save(self, item: PendingVariantLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingVariantLedger]: ...


@dataclass
class MemoryPendingVariantLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingVariantLedger]
    order: list[str]

    def find(self, code: str) -> PendingVariantLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingVariantLedger) -> None:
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

    def list(self) -> list[PendingVariantLedger]:
        out: list[PendingVariantLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_variant_ledger_store() -> PendingVariantLedgerStore:
    return MemoryPendingVariantLedgerStore(items={}, order=[])


@dataclass
class CachedPendingVariantLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingVariantLedgerStore
    entries: dict[str, PendingVariantLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingVariantLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingVariantLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingVariantLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingVariantLedger]:
        return self.inner.list()


def new_cached_pending_variant_ledger_store(
    inner: MemoryPendingVariantLedgerStore,
    ttl: int,
    clock: Clock,
) -> PendingVariantLedgerStore:
    return CachedPendingVariantLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingVariantLedgerQuery:
    """Selects pending variant ledgers. Empty fields match all."""

    title: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingVariantLedger) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingVariantLedger]) -> list[PendingVariantLedger]:
        matched: list[PendingVariantLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_variant_ledgers(
    store: PendingVariantLedgerStore,
    query: PendingVariantLedgerQuery,
) -> list[PendingVariantLedger]:
    return query.apply(store.list())


class PendingVariantLedgerAdjuster(Protocol):
    """One step of the pending variant ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingVariantLedger, value: float) -> float: ...


@dataclass
class RoundingPendingVariantLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingVariantLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumPendingVariantLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingVariantLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitlePendingVariantLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: PendingVariantLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PendingVariantLedgerEngine:
    """Runs the pending variant ledger steps in order and keeps a trace of each."""

    steps: list[PendingVariantLedgerAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PendingVariantLedger) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[PendingVariantLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_pending_variant_ledger_engine() -> PendingVariantLedgerEngine:
    return PendingVariantLedgerEngine(
        steps=[RoundingPendingVariantLedgerAdjuster(step=0.5), MinimumPendingVariantLedgerAdjuster(minimum=48.1), TitlePendingVariantLedgerAdjuster(factors={"retail": 0.99, "south": 0.99})],
        trace=[],
        floor=4.1,
        ceiling=3828.1,
    )


@dataclass
class PendingVariantLedgerCoordinator:
    """Moves pending variant ledgers through their life cycle and keeps a journal of what it did."""

    store: PendingVariantLedgerStore
    validator: PendingVariantLedgerValidator
    clock: Clock
    journal: list[str]
    engine: PendingVariantLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending variant ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingVariantLedgerStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending variant ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingVariantLedgerStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending variant ledger {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_pending_variant_ledger_coordinator(
    store: PendingVariantLedgerStore,
    clock: Clock,
) -> PendingVariantLedgerCoordinator:
    return PendingVariantLedgerCoordinator(
        store=store,
        validator=default_pending_variant_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_variant_ledger_engine(),
    )


def pending_variant_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def pending_variant_ledger_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def pending_variant_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 59127.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 59127.0:
            break
        spent += amount
        accepted += 1
    return accepted
