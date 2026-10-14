"""Chargeback reservations: the record, its validation rules, stores, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.snapshot.warehouse_credit_variance import WarehouseCreditVariance
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ChargebackReservationStatus(StrEnum):
    """Where a chargeback reservation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ChargebackReservation:
    """A chargeback reservation. Its code is unique within a tenant."""

    code: str
    label: str
    batch_size: int
    category: str
    floor_value: float
    accuracy: float
    created_at: int
    partition: str
    checksum: str
    status: ChargebackReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackReservationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ChargebackReservationStatus) -> bool:
        match self.status:
            case ChargebackReservationStatus.CREATED:
                match next_:
                    case ChargebackReservationStatus.VALIDATED | ChargebackReservationStatus.RETIRED:
                        return True
                return False
            case ChargebackReservationStatus.VALIDATED:
                match next_:
                    case ChargebackReservationStatus.RETIRED:
                        return True
                return False
            case ChargebackReservationStatus.PUBLISHED:
                return next_ == ChargebackReservationStatus.RETIRED
        return False

    def move_to(self, next_: ChargebackReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_exposure(self) -> float:
        return round(self.accuracy * float(self.batch_size), 2)

    def copy(self) -> ChargebackReservation:
        return ChargebackReservation(
            code=self.code,
            label=self.label,
            batch_size=self.batch_size,
            category=self.category,
            floor_value=self.floor_value,
            accuracy=self.accuracy,
            created_at=self.created_at,
            partition=self.partition,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_chargeback_reservation(code: str, label: str) -> ChargebackReservation:
    """Starts a chargeback reservation in status created."""
    return ChargebackReservation(
        code=code,
        label=label,
        batch_size=0,
        category="",
        floor_value=0.0,
        accuracy=0.0,
        created_at=0,
        partition="",
        checksum="",
        status=ChargebackReservationStatus.CREATED,
    )


class ChargebackReservationRule(Protocol):
    """A rule a chargeback reservation must pass. Check returns its problems, or none."""

    def check(self, item: ChargebackReservation) -> list[str]: ...


@dataclass
class ChargebackReservationLabelLengthRule:
    max_length: int

    def check(self, item: ChargebackReservation) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackReservationPartitionLengthRule:
    max_length: int

    def check(self, item: ChargebackReservation) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackReservationFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: ChargebackReservation) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ChargebackReservationAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: ChargebackReservation) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ChargebackReservationCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ChargebackReservation) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ChargebackReservationValidator:
    """Runs every rule of a chargeback reservation."""

    rules: list[ChargebackReservationRule]

    def validate(self, item: ChargebackReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ChargebackReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ChargebackReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_chargeback_reservation_validator() -> ChargebackReservationValidator:
    return ChargebackReservationValidator(
        rules=[ChargebackReservationLabelLengthRule(max_length=86400), ChargebackReservationPartitionLengthRule(max_length=3600), ChargebackReservationFloorValueRangeRule(min=6.6, max=4161.1), ChargebackReservationAccuracyRangeRule(min=4.2, max=576.5), ChargebackReservationCreatedAtRangeRule(min=32, max=64)],
    )


class ChargebackReservationStore(Protocol):
    """Keeps chargeback reservations by code."""

    def find(self, code: str) -> ChargebackReservation | None: ...

    def save(self, item: ChargebackReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ChargebackReservation]: ...


@dataclass
class MemoryChargebackReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ChargebackReservation]
    order: list[str]

    def find(self, code: str) -> ChargebackReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ChargebackReservation) -> None:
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

    def list(self) -> list[ChargebackReservation]:
        out: list[ChargebackReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_chargeback_reservation_store() -> ChargebackReservationStore:
    return MemoryChargebackReservationStore(items={}, order=[])


@dataclass
class CachedChargebackReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryChargebackReservationStore
    entries: dict[str, ChargebackReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ChargebackReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ChargebackReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ChargebackReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ChargebackReservation]:
        return self.inner.list()


def new_cached_chargeback_reservation_store(
    inner: MemoryChargebackReservationStore,
    ttl: int,
    clock: Clock,
) -> ChargebackReservationStore:
    return CachedChargebackReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ChargebackReservationQuery:
    """Selects chargeback reservations. Empty fields match all."""

    category: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: ChargebackReservation) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ChargebackReservation]) -> list[ChargebackReservation]:
        matched: list[ChargebackReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_chargeback_reservations(
    store: ChargebackReservationStore,
    query: ChargebackReservationQuery,
) -> list[ChargebackReservation]:
    return query.apply(store.list())


@dataclass
class ChargebackReservationReport:
    """Totals of chargeback reservations by category."""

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


def build_chargeback_reservation_report(
    title: str,
    items: list[ChargebackReservation],
    clock: Clock,
) -> ChargebackReservationReport:
    groups: dict[str, list[ChargebackReservation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ChargebackReservation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return ChargebackReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ChargebackReservationWorkflow:
    """Moves chargeback reservations through their life cycle and keeps a journal of what it did."""

    store: ChargebackReservationStore
    validator: ChargebackReservationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(ChargebackReservationStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ChargebackReservationStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_chargeback_reservation_workflow(
    store: ChargebackReservationStore,
    clock: Clock,
) -> ChargebackReservationWorkflow:
    return ChargebackReservationWorkflow(
        store=store,
        validator=default_chargeback_reservation_validator(),
        clock=clock,
        journal=[],
    )


def chargeback_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.83
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def chargeback_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def normalize_chargeback_reservation_code(code: str) -> str:
    """Puts a chargeback reservation code in its canonical CR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CR-"):
        return clean
    return f"CR-{clean.replace(' ', '-')}"


def chargeback_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 55452.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 55452.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_warehouse_credit_variances_for_reservation(items: list[WarehouseCreditVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_chargeback_reservations_from_variance(
    items: list[WarehouseCreditVariance],
) -> list[ChargebackReservation]:
    out: list[ChargebackReservation] = []
    for item in items:
        derived = new_chargeback_reservation(item.code + "-draft", item.label())
        out.append(derived)
    return out
