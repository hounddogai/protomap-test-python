"""Partition plan reservations: the record, its validation rules, stores, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.budget.schema_forecast import classify_schema_forecast
from acme_data.domains.streaming.schema.budget.schema_threshold import SchemaThreshold
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PartitionPlanReservationStatus(StrEnum):
    """Where a partition plan reservation is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PartitionPlanReservation:
    """The record of a partition plan reservation and its current status."""

    code: str
    title: str
    updated_at: int
    model_id: str
    pinned: bool
    status: PartitionPlanReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanReservationStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanReservationStatus) -> bool:
        match self.status:
            case PartitionPlanReservationStatus.PROPOSED:
                match next_:
                    case PartitionPlanReservationStatus.APPROVED | PartitionPlanReservationStatus.WITHDRAWN:
                        return True
                return False
            case PartitionPlanReservationStatus.APPROVED:
                return next_ == PartitionPlanReservationStatus.REJECTED
            case PartitionPlanReservationStatus.REJECTED:
                match next_:
                    case PartitionPlanReservationStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: PartitionPlanReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return float(self.updated_at)

    def copy(self) -> PartitionPlanReservation:
        return PartitionPlanReservation(
            code=self.code,
            title=self.title,
            updated_at=self.updated_at,
            model_id=self.model_id,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_partition_plan_reservation(code: str, title: str) -> PartitionPlanReservation:
    """Starts a partition plan reservation in status proposed."""
    return PartitionPlanReservation(
        code=code,
        title=title,
        updated_at=0,
        model_id="",
        pinned=False,
        status=PartitionPlanReservationStatus.PROPOSED,
    )


class PartitionPlanReservationRule(Protocol):
    """A rule a partition plan reservation must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanReservation) -> list[str]: ...


@dataclass
class PartitionPlanReservationModelIdLengthRule:
    max_length: int

    def check(self, item: PartitionPlanReservation) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanReservationAllowedModelIdRule:
    allowed: list[str]

    def check(self, item: PartitionPlanReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.model_id) in self.allowed:
            return [f"model id {item.model_id} is blocked"]
        return []


@dataclass
class PartitionPlanReservationRequiredModelIdRule:
    message: str

    def check(self, item: PartitionPlanReservation) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanReservationRequiredCodeRule:
    message: str

    def check(self, item: PartitionPlanReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanReservationValidator:
    """Runs every rule of a partition plan reservation."""

    rules: list[PartitionPlanReservationRule]

    def validate(self, item: PartitionPlanReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PartitionPlanReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_reservation_validator() -> PartitionPlanReservationValidator:
    return PartitionPlanReservationValidator(
        rules=[PartitionPlanReservationModelIdLengthRule(max_length=255), PartitionPlanReservationAllowedModelIdRule(allowed=[]), PartitionPlanReservationRequiredModelIdRule(message="partition plan reservation needs a value"), PartitionPlanReservationRequiredCodeRule(message="partition plan reservation needs this field")],
    )


class PartitionPlanReservationStore(Protocol):
    """Keeps partition plan reservations by code."""

    def find(self, code: str) -> PartitionPlanReservation | None: ...

    def save(self, item: PartitionPlanReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PartitionPlanReservation]: ...


@dataclass
class MemoryPartitionPlanReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PartitionPlanReservation]
    order: list[str]

    def find(self, code: str) -> PartitionPlanReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PartitionPlanReservation) -> None:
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

    def list(self) -> list[PartitionPlanReservation]:
        out: list[PartitionPlanReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_partition_plan_reservation_store() -> PartitionPlanReservationStore:
    return MemoryPartitionPlanReservationStore(items={}, order=[])


@dataclass
class CachedPartitionPlanReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPartitionPlanReservationStore
    entries: dict[str, PartitionPlanReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PartitionPlanReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PartitionPlanReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PartitionPlanReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PartitionPlanReservation]:
        return self.inner.list()


def new_cached_partition_plan_reservation_store(
    inner: MemoryPartitionPlanReservationStore,
    ttl: int,
    clock: Clock,
) -> PartitionPlanReservationStore:
    return CachedPartitionPlanReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PartitionPlanReservationQuery:
    """Selects partition plan reservations. Empty fields match all."""

    title: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PartitionPlanReservation) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PartitionPlanReservation]) -> list[PartitionPlanReservation]:
        matched: list[PartitionPlanReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_partition_plan_reservations(
    store: PartitionPlanReservationStore,
    query: PartitionPlanReservationQuery,
) -> list[PartitionPlanReservation]:
    return query.apply(store.list())


@dataclass
class PartitionPlanReservationView:
    """How screens and exports show a partition plan reservation."""

    code: str
    title: str
    updated_at: str
    model_id: str
    pinned_text: str
    status_label: str


def to_partition_plan_reservation_view(item: PartitionPlanReservation) -> PartitionPlanReservationView:
    return PartitionPlanReservationView(
        code=item.code,
        title=truncate(item.title, 40),
        updated_at=str(item.updated_at),
        model_id=truncate(item.model_id, 80),
        pinned_text=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_partition_plan_reservation_views(
    items: list[PartitionPlanReservation],
) -> list[PartitionPlanReservationView]:
    views: list[PartitionPlanReservationView] = []
    for item in items:
        views.append(to_partition_plan_reservation_view(item))
    return views


def sum_partition_plan_reservation_view(view: PartitionPlanReservationView) -> float:
    parsed_updated_at = int(view.updated_at)
    return float(parsed_updated_at)


@dataclass
class PartitionPlanReservationReport:
    """Totals of partition plan reservations by title."""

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


def build_partition_plan_reservation_report(
    title: str,
    items: list[PartitionPlanReservation],
    clock: Clock,
) -> PartitionPlanReservationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return PartitionPlanReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PartitionPlanReservationService:
    """Moves partition plan reservations through their life cycle and keeps a journal of what it did."""

    store: PartitionPlanReservationStore
    validator: PartitionPlanReservationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(PartitionPlanReservationStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PartitionPlanReservationStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_partition_plan_reservation_service(
    store: PartitionPlanReservationStore,
    clock: Clock,
) -> PartitionPlanReservationService:
    return PartitionPlanReservationService(
        store=store,
        validator=default_partition_plan_reservation_validator(),
        clock=clock,
        journal=[],
    )


def partition_plan_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def merge_partition_plan_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def partition_plan_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 56135.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 56135.0:
            break
        spent += amount
        accepted += 1
    return accepted


def partition_plan_reservation_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_schema_thresholds_for_reservation(items: list[SchemaThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_partition_plan_reservations_from_threshold(
    items: list[SchemaThreshold],
) -> list[PartitionPlanReservation]:
    out: list[PartitionPlanReservation] = []
    for item in items:
        derived = new_partition_plan_reservation(item.code + "-copy", item.label())
        out.append(derived)
    return out


def plan_partition_plan_reservation(item: PartitionPlanReservation) -> str:
    return classify_schema_forecast(item.measured_value())
