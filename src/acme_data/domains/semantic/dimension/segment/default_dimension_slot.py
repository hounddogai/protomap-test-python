"""Default dimension slots: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.slot.pending_measure_override import classify_pending_measure_override
from acme_data.domains.semantic.measure.slot.seasonal_measure_slot import SeasonalMeasureSlot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class DefaultDimensionSlotStatus(StrEnum):
    """Where a default dimension slot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DefaultDimensionSlot:
    """The record of a default dimension slot and its current status."""

    code: str
    label: str
    contact_email: str
    external_ref: str
    region: str
    amount: float
    status: DefaultDimensionSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultDimensionSlotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DefaultDimensionSlotStatus) -> bool:
        match self.status:
            case DefaultDimensionSlotStatus.DRAFT:
                match next_:
                    case DefaultDimensionSlotStatus.SUSPENDED:
                        return True
                return False
            case DefaultDimensionSlotStatus.PENDING:
                match next_:
                    case DefaultDimensionSlotStatus.CLOSED:
                        return True
                return False
            case DefaultDimensionSlotStatus.ACTIVE:
                match next_:
                    case DefaultDimensionSlotStatus.CLOSED:
                        return True
                return False
            case DefaultDimensionSlotStatus.SUSPENDED:
                match next_:
                    case DefaultDimensionSlotStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultDimensionSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default dimension slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> DefaultDimensionSlot:
        return DefaultDimensionSlot(
            code=self.code,
            label=self.label,
            contact_email=self.contact_email,
            external_ref=self.external_ref,
            region=self.region,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_default_dimension_slot(code: str, label: str) -> DefaultDimensionSlot:
    """Starts a default dimension slot in status draft."""
    return DefaultDimensionSlot(
        code=code,
        label=label,
        contact_email="",
        external_ref="",
        region="",
        amount=0.0,
        status=DefaultDimensionSlotStatus.DRAFT,
    )


class DefaultDimensionSlotRule(Protocol):
    """A rule a default dimension slot must pass. Check returns its problems, or none."""

    def check(self, item: DefaultDimensionSlot) -> list[str]: ...


@dataclass
class DefaultDimensionSlotRequiredExternalRefRule:
    message: str

    def check(self, item: DefaultDimensionSlot) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultDimensionSlotCodeLengthRule:
    max_length: int

    def check(self, item: DefaultDimensionSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultDimensionSlotCodePrefixRule:
    prefix: str

    def check(self, item: DefaultDimensionSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultDimensionSlotValidator:
    """Runs every rule of a default dimension slot."""

    rules: list[DefaultDimensionSlotRule]

    def validate(self, item: DefaultDimensionSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultDimensionSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultDimensionSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_dimension_slot_validator() -> DefaultDimensionSlotValidator:
    return DefaultDimensionSlotValidator(
        rules=[DefaultDimensionSlotRequiredExternalRefRule(message="default dimension slot needs this field"), DefaultDimensionSlotCodeLengthRule(max_length=16), DefaultDimensionSlotCodePrefixRule(prefix="Q")],
    )


class DefaultDimensionSlotStore(Protocol):
    """Keeps default dimension slots by code."""

    def find(self, code: str) -> DefaultDimensionSlot | None: ...

    def save(self, item: DefaultDimensionSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultDimensionSlot]: ...


@dataclass
class MemoryDefaultDimensionSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultDimensionSlot]
    order: list[str]

    def find(self, code: str) -> DefaultDimensionSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultDimensionSlot) -> None:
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

    def list(self) -> list[DefaultDimensionSlot]:
        out: list[DefaultDimensionSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_dimension_slot_store() -> DefaultDimensionSlotStore:
    return MemoryDefaultDimensionSlotStore(items={}, order=[])


@dataclass
class CachedDefaultDimensionSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultDimensionSlotStore
    entries: dict[str, DefaultDimensionSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultDimensionSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultDimensionSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultDimensionSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultDimensionSlot]:
        return self.inner.list()


def new_cached_default_dimension_slot_store(
    inner: MemoryDefaultDimensionSlotStore,
    ttl: int,
    clock: Clock,
) -> DefaultDimensionSlotStore:
    return CachedDefaultDimensionSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultDimensionSlotQuery:
    """Selects default dimension slots. Empty fields match all."""

    region: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultDimensionSlot) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultDimensionSlot]) -> list[DefaultDimensionSlot]:
        matched: list[DefaultDimensionSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_dimension_slots(
    store: DefaultDimensionSlotStore,
    query: DefaultDimensionSlotQuery,
) -> list[DefaultDimensionSlot]:
    return query.apply(store.list())


@dataclass
class DefaultDimensionSlotManager:
    """Moves default dimension slots through their life cycle and keeps a journal of what it did."""

    store: DefaultDimensionSlotStore
    validator: DefaultDimensionSlotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default dimension slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultDimensionSlotStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default dimension slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultDimensionSlotStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_default_dimension_slot_manager(
    store: DefaultDimensionSlotStore,
    clock: Clock,
) -> DefaultDimensionSlotManager:
    return DefaultDimensionSlotManager(
        store=store,
        validator=default_default_dimension_slot_validator(),
        clock=clock,
        journal=[],
    )


def merge_default_dimension_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_dimension_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 5545.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 5545.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_seasonal_measure_slots_for_slot(items: list[SeasonalMeasureSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_default_dimension_slots_from_slot(items: list[SeasonalMeasureSlot]) -> list[DefaultDimensionSlot]:
    out: list[DefaultDimensionSlot] = []
    for item in items:
        derived = new_default_dimension_slot(item.code + "-copy", item.label())
        out.append(derived)
    return out


def reconcile_default_dimension_slot(item: DefaultDimensionSlot) -> str:
    return classify_pending_measure_override(item.measured_value())
