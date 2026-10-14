"""Primary consumer lag reservations: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryConsumerLagReservationStatus(StrEnum):
    """Where a primary consumer lag reservation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PrimaryConsumerLagReservation:
    """A primary consumer lag reservation as the consumer lag team keeps it."""

    code: str
    label: str
    category: str
    visible: bool
    drift: float
    unit: str
    external_ref: str
    floor_value: float
    pinned: bool
    status: PrimaryConsumerLagReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryConsumerLagReservationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PrimaryConsumerLagReservationStatus) -> bool:
        match self.status:
            case PrimaryConsumerLagReservationStatus.PLANNED:
                return next_ == PrimaryConsumerLagReservationStatus.COMPLETED or next_ == PrimaryConsumerLagReservationStatus.CANCELLED
            case PrimaryConsumerLagReservationStatus.SCHEDULED:
                match next_:
                    case PrimaryConsumerLagReservationStatus.CANCELLED:
                        return True
                return False
            case PrimaryConsumerLagReservationStatus.IN_PROGRESS:
                return next_ == PrimaryConsumerLagReservationStatus.COMPLETED or next_ == PrimaryConsumerLagReservationStatus.CANCELLED
            case PrimaryConsumerLagReservationStatus.COMPLETED:
                match next_:
                    case PrimaryConsumerLagReservationStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryConsumerLagReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary consumer lag reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_value(self) -> float:
        return round(self.drift - self.floor_value, 2)

    def copy(self) -> PrimaryConsumerLagReservation:
        return PrimaryConsumerLagReservation(
            code=self.code,
            label=self.label,
            category=self.category,
            visible=self.visible,
            drift=self.drift,
            unit=self.unit,
            external_ref=self.external_ref,
            floor_value=self.floor_value,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_primary_consumer_lag_reservation(code: str, label: str) -> PrimaryConsumerLagReservation:
    """Starts a primary consumer lag reservation in status planned."""
    return PrimaryConsumerLagReservation(
        code=code,
        label=label,
        category="",
        visible=False,
        drift=0.0,
        unit="",
        external_ref="",
        floor_value=0.0,
        pinned=False,
        status=PrimaryConsumerLagReservationStatus.PLANNED,
    )


class PrimaryConsumerLagReservationRule(Protocol):
    """A rule a primary consumer lag reservation must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryConsumerLagReservation) -> list[str]: ...


@dataclass
class PrimaryConsumerLagReservationLabelLengthRule:
    max_length: int

    def check(self, item: PrimaryConsumerLagReservation) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryConsumerLagReservationVisibleGuardRule:
    limit: float

    def check(self, item: PrimaryConsumerLagReservation) -> list[str]:
        if item.visible and item.drift > self.limit:
            return [f"drift {item.drift} exceeds {self.limit} while visible"]
        return []


@dataclass
class PrimaryConsumerLagReservationDriftRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryConsumerLagReservation) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryConsumerLagReservationCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryConsumerLagReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryConsumerLagReservationValidator:
    """Runs every rule of a primary consumer lag reservation."""

    rules: list[PrimaryConsumerLagReservationRule]

    def validate(self, item: PrimaryConsumerLagReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryConsumerLagReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryConsumerLagReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_consumer_lag_reservation_validator() -> PrimaryConsumerLagReservationValidator:
    return PrimaryConsumerLagReservationValidator(
        rules=[PrimaryConsumerLagReservationLabelLengthRule(max_length=80), PrimaryConsumerLagReservationVisibleGuardRule(limit=4.2), PrimaryConsumerLagReservationDriftRangeRule(min=0.4, max=496.5), PrimaryConsumerLagReservationCodeLengthRule(max_length=3600)],
    )


class PrimaryConsumerLagReservationStore(Protocol):
    """Keeps primary consumer lag reservations by code."""

    def find(self, code: str) -> PrimaryConsumerLagReservation | None: ...

    def save(self, item: PrimaryConsumerLagReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryConsumerLagReservation]: ...


@dataclass
class MemoryPrimaryConsumerLagReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryConsumerLagReservation]
    order: list[str]

    def find(self, code: str) -> PrimaryConsumerLagReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryConsumerLagReservation) -> None:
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

    def list(self) -> list[PrimaryConsumerLagReservation]:
        out: list[PrimaryConsumerLagReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_consumer_lag_reservation_store() -> PrimaryConsumerLagReservationStore:
    return MemoryPrimaryConsumerLagReservationStore(items={}, order=[])


@dataclass
class CachedPrimaryConsumerLagReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryConsumerLagReservationStore
    entries: dict[str, PrimaryConsumerLagReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryConsumerLagReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryConsumerLagReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryConsumerLagReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryConsumerLagReservation]:
        return self.inner.list()


def new_cached_primary_consumer_lag_reservation_store(
    inner: MemoryPrimaryConsumerLagReservationStore,
    ttl: int,
    clock: Clock,
) -> PrimaryConsumerLagReservationStore:
    return CachedPrimaryConsumerLagReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryConsumerLagReservationQuery:
    """Selects primary consumer lag reservations. Empty fields match all."""

    category: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryConsumerLagReservation) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryConsumerLagReservation]) -> list[PrimaryConsumerLagReservation]:
        matched: list[PrimaryConsumerLagReservation] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_consumer_lag_reservations(
    store: PrimaryConsumerLagReservationStore,
    query: PrimaryConsumerLagReservationQuery,
) -> list[PrimaryConsumerLagReservation]:
    return query.apply(store.list())


@dataclass
class PrimaryConsumerLagReservationReport:
    """Totals of primary consumer lag reservations by category."""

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


def build_primary_consumer_lag_reservation_report(
    title: str,
    items: list[PrimaryConsumerLagReservation],
    clock: Clock,
) -> PrimaryConsumerLagReservationReport:
    groups: dict[str, list[PrimaryConsumerLagReservation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryConsumerLagReservation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return PrimaryConsumerLagReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_consumer_lag_reservation_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_primary_consumer_lag_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
