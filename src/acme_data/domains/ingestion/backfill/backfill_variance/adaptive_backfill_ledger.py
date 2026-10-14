"""Adaptive backfill ledgers: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.slot.tiered_cursor_target import (
    TieredCursorTarget,
    classify_tiered_cursor_target,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class AdaptiveBackfillLedgerStatus(StrEnum):
    """Where a adaptive backfill ledger is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AdaptiveBackfillLedger:
    """A adaptive backfill ledger as the backfill team keeps it."""

    code: str
    label: str
    discount: float
    archived: bool
    column: str
    name: str
    partition: str
    version: int
    cost: float
    contact_email: str
    updated_at: int
    status: AdaptiveBackfillLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveBackfillLedgerStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveBackfillLedgerStatus) -> bool:
        match self.status:
            case AdaptiveBackfillLedgerStatus.CREATED:
                match next_:
                    case AdaptiveBackfillLedgerStatus.VALIDATED:
                        return True
                return False
            case AdaptiveBackfillLedgerStatus.VALIDATED:
                return next_ == AdaptiveBackfillLedgerStatus.PUBLISHED
            case AdaptiveBackfillLedgerStatus.PUBLISHED:
                match next_:
                    case AdaptiveBackfillLedgerStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveBackfillLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive backfill ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{'adaptive backfill ledger'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(self.cost + self.discount, 2)

    def copy(self) -> AdaptiveBackfillLedger:
        return AdaptiveBackfillLedger(
            code=self.code,
            label=self.label,
            discount=self.discount,
            archived=self.archived,
            column=self.column,
            name=self.name,
            partition=self.partition,
            version=self.version,
            cost=self.cost,
            contact_email=self.contact_email,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_backfill_ledger(code: str, label: str) -> AdaptiveBackfillLedger:
    """Starts a adaptive backfill ledger in status created."""
    return AdaptiveBackfillLedger(
        code=code,
        label=label,
        discount=0.0,
        archived=False,
        column="",
        name="",
        partition="",
        version=0,
        cost=0.0,
        contact_email="",
        updated_at=0,
        status=AdaptiveBackfillLedgerStatus.CREATED,
    )


class AdaptiveBackfillLedgerRule(Protocol):
    """A rule a adaptive backfill ledger must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveBackfillLedger) -> list[str]: ...


@dataclass
class AdaptiveBackfillLedgerRequiredLabelRule:
    message: str

    def check(self, item: AdaptiveBackfillLedger) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveBackfillLedgerRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveBackfillLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveBackfillLedgerArchivedGuardRule:
    limit: float

    def check(self, item: AdaptiveBackfillLedger) -> list[str]:
        if item.archived and item.discount > self.limit:
            return [f"discount {item.discount} exceeds {self.limit} while archived"]
        return []


@dataclass
class AdaptiveBackfillLedgerValidator:
    """Runs every rule of a adaptive backfill ledger."""

    rules: list[AdaptiveBackfillLedgerRule]

    def validate(self, item: AdaptiveBackfillLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveBackfillLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveBackfillLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_backfill_ledger_validator() -> AdaptiveBackfillLedgerValidator:
    return AdaptiveBackfillLedgerValidator(
        rules=[AdaptiveBackfillLedgerRequiredLabelRule(message="adaptive backfill ledger needs a value"), AdaptiveBackfillLedgerRequiredCodeRule(message="adaptive backfill ledger needs an entry"), AdaptiveBackfillLedgerArchivedGuardRule(limit=8.6)],
    )


class AdaptiveBackfillLedgerStore(Protocol):
    """Keeps adaptive backfill ledgers by code."""

    def find(self, code: str) -> AdaptiveBackfillLedger | None: ...

    def save(self, item: AdaptiveBackfillLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveBackfillLedger]: ...


@dataclass
class MemoryAdaptiveBackfillLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveBackfillLedger]
    order: list[str]

    def find(self, code: str) -> AdaptiveBackfillLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveBackfillLedger) -> None:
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

    def list(self) -> list[AdaptiveBackfillLedger]:
        out: list[AdaptiveBackfillLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_backfill_ledger_store() -> AdaptiveBackfillLedgerStore:
    return MemoryAdaptiveBackfillLedgerStore(items={}, order=[])


@dataclass
class CachedAdaptiveBackfillLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveBackfillLedgerStore
    entries: dict[str, AdaptiveBackfillLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveBackfillLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveBackfillLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveBackfillLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveBackfillLedger]:
        return self.inner.list()


def new_cached_adaptive_backfill_ledger_store(
    inner: MemoryAdaptiveBackfillLedgerStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveBackfillLedgerStore:
    return CachedAdaptiveBackfillLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveBackfillLedgerQuery:
    """Selects adaptive backfill ledgers. Empty fields match all."""

    label: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveBackfillLedger) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveBackfillLedger]) -> list[AdaptiveBackfillLedger]:
        matched: list[AdaptiveBackfillLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_backfill_ledgers(
    store: AdaptiveBackfillLedgerStore,
    query: AdaptiveBackfillLedgerQuery,
) -> list[AdaptiveBackfillLedger]:
    return query.apply(store.list())


class AdaptiveBackfillLedgerModifier(Protocol):
    """One step of the adaptive backfill ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveBackfillLedger, value: float) -> float: ...


@dataclass
class PercentAdaptiveBackfillLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveBackfillLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelAdaptiveBackfillLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: AdaptiveBackfillLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredAdaptiveBackfillLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveBackfillLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AdaptiveBackfillLedgerEngine:
    """Runs the adaptive backfill ledger steps in order and keeps a trace of each."""

    steps: list[AdaptiveBackfillLedgerModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveBackfillLedger) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveBackfillLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_backfill_ledger_engine() -> AdaptiveBackfillLedgerEngine:
    return AdaptiveBackfillLedgerEngine(
        steps=[PercentAdaptiveBackfillLedgerAdjuster(percent=10.9), LabelAdaptiveBackfillLedgerAdjuster(factors={"online": 1.31, "north": 0.84, "central": 1.05}), TieredAdaptiveBackfillLedgerAdjuster(bounds=[167.0, 1212.0, 6936.0, 9947.0], rates=[0.81, 1.04, 0.85, 1.0])],
        trace=[],
        floor=4.8,
        ceiling=55407.8,
    )


@dataclass
class AdaptiveBackfillLedgerView:
    """How screens and exports show a adaptive backfill ledger."""

    code_text: str
    label: str
    discount: str
    archived: str
    column: str
    name: str
    partition: str
    version: str
    cost: str
    contact_email_text: str
    updated_at: str
    status_label: str


def to_adaptive_backfill_ledger_view(item: AdaptiveBackfillLedger) -> AdaptiveBackfillLedgerView:
    return AdaptiveBackfillLedgerView(
        code_text=truncate(item.code, 64),
        label=truncate(item.label, 80),
        discount=format(item.discount, ".2f"),
        archived=f"{item.archived}",
        column=item.column,
        name=truncate(item.name, 64),
        partition=truncate(item.partition, 64),
        version=str(item.version),
        cost=format(item.cost, ".2f"),
        contact_email_text=item.contact_email,
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_backfill_ledger_views(items: list[AdaptiveBackfillLedger]) -> list[AdaptiveBackfillLedgerView]:
    views: list[AdaptiveBackfillLedgerView] = []
    for item in items:
        views.append(to_adaptive_backfill_ledger_view(item))
    return views


def sum_adaptive_backfill_ledger_view(view: AdaptiveBackfillLedgerView) -> float:
    parsed_discount = float(view.discount)
    parsed_version = int(view.version)
    parsed_cost = float(view.cost)
    return parsed_discount + float(parsed_version) + parsed_cost


@dataclass
class AdaptiveBackfillLedgerService:
    """Moves adaptive backfill ledgers through their life cycle and keeps a journal of what it did."""

    store: AdaptiveBackfillLedgerStore
    validator: AdaptiveBackfillLedgerValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveBackfillLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive backfill ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveBackfillLedgerStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive backfill ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveBackfillLedgerStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive backfill ledger {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_adaptive_backfill_ledger_service(
    store: AdaptiveBackfillLedgerStore,
    clock: Clock,
) -> AdaptiveBackfillLedgerService:
    return AdaptiveBackfillLedgerService(
        store=store,
        validator=default_adaptive_backfill_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_backfill_ledger_engine(),
    )


def normalize_adaptive_backfill_ledger_code(code: str) -> str:
    """Puts a adaptive backfill ledger code in its canonical ABL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ABL-"):
        return clean
    return f"ABL-{clean.replace(' ', '-')}"


def adaptive_backfill_ledger_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def adaptive_backfill_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.85
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_tiered_cursor_targets_for_ledger(items: list[TieredCursorTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_adaptive_backfill_ledgers_from_target(items: list[TieredCursorTarget]) -> list[AdaptiveBackfillLedger]:
    out: list[AdaptiveBackfillLedger] = []
    for item in items:
        derived = new_adaptive_backfill_ledger(item.code + "-plan", item.label())
        out.append(derived)
    return out


def compute_adaptive_backfill_ledger(item: AdaptiveBackfillLedger) -> str:
    return classify_tiered_cursor_target(item.weighted_exposure())
