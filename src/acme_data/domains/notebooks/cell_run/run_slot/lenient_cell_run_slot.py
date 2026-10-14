"""Lenient cell run slots: the record, its validation rules, stores, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.schedule.mapping.fallback_schedule_item import (
    normalize_fallback_schedule_item_code,
)
from acme_data.domains.notebooks.schedule.mapping.manual_schedule_request import ManualScheduleRequest
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class LenientCellRunSlotStatus(StrEnum):
    """Where a lenient cell run slot is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LenientCellRunSlot:
    """The record of a lenient cell run slot and its current status."""

    code: str
    label: str
    partition: str
    country: str
    currency: str
    accuracy: float
    notes: str
    discount: float
    external_ref: str
    region: str
    status: LenientCellRunSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientCellRunSlotStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LenientCellRunSlotStatus) -> bool:
        match self.status:
            case LenientCellRunSlotStatus.REQUESTED:
                match next_:
                    case LenientCellRunSlotStatus.GRANTED | LenientCellRunSlotStatus.EXPIRED:
                        return True
                return False
            case LenientCellRunSlotStatus.GRANTED:
                return next_ == LenientCellRunSlotStatus.REVOKED
            case LenientCellRunSlotStatus.REVOKED:
                return next_ == LenientCellRunSlotStatus.EXPIRED
        return False

    def move_to(self, next_: LenientCellRunSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient cell run slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_volume(self) -> float:
        return round(self.accuracy * self.discount, 2)

    def copy(self) -> LenientCellRunSlot:
        return LenientCellRunSlot(
            code=self.code,
            label=self.label,
            partition=self.partition,
            country=self.country,
            currency=self.currency,
            accuracy=self.accuracy,
            notes=self.notes,
            discount=self.discount,
            external_ref=self.external_ref,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_lenient_cell_run_slot(code: str, label: str) -> LenientCellRunSlot:
    """Starts a lenient cell run slot in status requested."""
    return LenientCellRunSlot(
        code=code,
        label=label,
        partition="",
        country="",
        currency="",
        accuracy=0.0,
        notes="",
        discount=0.0,
        external_ref="",
        region="",
        status=LenientCellRunSlotStatus.REQUESTED,
    )


class LenientCellRunSlotRule(Protocol):
    """A rule a lenient cell run slot must pass. Check returns its problems, or none."""

    def check(self, item: LenientCellRunSlot) -> list[str]: ...


@dataclass
class LenientCellRunSlotCodePrefixRule:
    prefix: str

    def check(self, item: LenientCellRunSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientCellRunSlotRequiredCountryRule:
    message: str

    def check(self, item: LenientCellRunSlot) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientCellRunSlotRequiredCodeRule:
    message: str

    def check(self, item: LenientCellRunSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientCellRunSlotValidator:
    """Runs every rule of a lenient cell run slot."""

    rules: list[LenientCellRunSlotRule]

    def validate(self, item: LenientCellRunSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientCellRunSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientCellRunSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_cell_run_slot_validator() -> LenientCellRunSlotValidator:
    return LenientCellRunSlotValidator(
        rules=[LenientCellRunSlotCodePrefixRule(prefix="OPS"), LenientCellRunSlotRequiredCountryRule(message="lenient cell run slot needs this field"), LenientCellRunSlotRequiredCodeRule(message="lenient cell run slot needs an entry")],
    )


class LenientCellRunSlotStore(Protocol):
    """Keeps lenient cell run slots by code."""

    def find(self, code: str) -> LenientCellRunSlot | None: ...

    def save(self, item: LenientCellRunSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientCellRunSlot]: ...


@dataclass
class MemoryLenientCellRunSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientCellRunSlot]
    order: list[str]

    def find(self, code: str) -> LenientCellRunSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientCellRunSlot) -> None:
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

    def list(self) -> list[LenientCellRunSlot]:
        out: list[LenientCellRunSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_cell_run_slot_store() -> LenientCellRunSlotStore:
    return MemoryLenientCellRunSlotStore(items={}, order=[])


@dataclass
class CachedLenientCellRunSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientCellRunSlotStore
    entries: dict[str, LenientCellRunSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientCellRunSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientCellRunSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientCellRunSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientCellRunSlot]:
        return self.inner.list()


def new_cached_lenient_cell_run_slot_store(
    inner: MemoryLenientCellRunSlotStore,
    ttl: int,
    clock: Clock,
) -> LenientCellRunSlotStore:
    return CachedLenientCellRunSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientCellRunSlotQuery:
    """Selects lenient cell run slots. Empty fields match all."""

    country: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientCellRunSlot) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientCellRunSlot]) -> list[LenientCellRunSlot]:
        matched: list[LenientCellRunSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_cell_run_slots(
    store: LenientCellRunSlotStore,
    query: LenientCellRunSlotQuery,
) -> list[LenientCellRunSlot]:
    return query.apply(store.list())


def lenient_cell_run_slot_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_lenient_cell_run_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_lenient_cell_run_slot(score: float) -> str:
    """Names the band a lenient cell run slot score falls in."""
    if score < 4.4:
        return "elevated"
    if score < 60.4:
        return "high"
    if score < 65.2:
        return "critical"
    if score < 99.1:
        return "low"
    return "watch"


def summarize_manual_schedule_requests_for_slot(items: list[ManualScheduleRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_lenient_cell_run_slots_from_request(items: list[ManualScheduleRequest]) -> list[LenientCellRunSlot]:
    out: list[LenientCellRunSlot] = []
    for item in items:
        derived = new_lenient_cell_run_slot(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def merge_lenient_cell_run_slot(item: LenientCellRunSlot) -> str:
    return normalize_fallback_schedule_item_code(item.code)
