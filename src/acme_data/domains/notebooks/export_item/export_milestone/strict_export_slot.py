"""Strict export slots: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.run_group.capped_cell_run_group import classify_capped_cell_run_group
from acme_data.domains.notebooks.cell_run.run_group.strict_cell_run_budget import StrictCellRunBudget
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class StrictExportSlotStatus(StrEnum):
    """Where a strict export slot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StrictExportSlot:
    """The record of a strict export slot and its current status."""

    code: str
    title: str
    label: str
    pinned: bool
    region: str
    partition: str
    amount: float
    status: StrictExportSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictExportSlotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StrictExportSlotStatus) -> bool:
        match self.status:
            case StrictExportSlotStatus.DRAFT:
                return next_ == StrictExportSlotStatus.SUSPENDED or next_ == StrictExportSlotStatus.CLOSED
            case StrictExportSlotStatus.PENDING:
                return next_ == StrictExportSlotStatus.ACTIVE or next_ == StrictExportSlotStatus.CLOSED
            case StrictExportSlotStatus.ACTIVE:
                return next_ == StrictExportSlotStatus.SUSPENDED or next_ == StrictExportSlotStatus.CLOSED
            case StrictExportSlotStatus.SUSPENDED:
                return next_ == StrictExportSlotStatus.CLOSED
        return False

    def move_to(self, next_: StrictExportSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict export slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> StrictExportSlot:
        return StrictExportSlot(
            code=self.code,
            title=self.title,
            label=self.label,
            pinned=self.pinned,
            region=self.region,
            partition=self.partition,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_strict_export_slot(code: str, title: str) -> StrictExportSlot:
    """Starts a strict export slot in status draft."""
    return StrictExportSlot(
        code=code,
        title=title,
        label="",
        pinned=False,
        region="",
        partition="",
        amount=0.0,
        status=StrictExportSlotStatus.DRAFT,
    )


class StrictExportSlotRule(Protocol):
    """A rule a strict export slot must pass. Check returns its problems, or none."""

    def check(self, item: StrictExportSlot) -> list[str]: ...


@dataclass
class StrictExportSlotPinnedGuardRule:
    limit: float

    def check(self, item: StrictExportSlot) -> list[str]:
        if item.pinned and item.amount > self.limit:
            return [f"amount {item.amount} exceeds {self.limit} while pinned"]
        return []


@dataclass
class StrictExportSlotRequiredRegionRule:
    message: str

    def check(self, item: StrictExportSlot) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictExportSlotRequiredCodeRule:
    message: str

    def check(self, item: StrictExportSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictExportSlotLabelLengthRule:
    max_length: int

    def check(self, item: StrictExportSlot) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictExportSlotValidator:
    """Runs every rule of a strict export slot."""

    rules: list[StrictExportSlotRule]

    def validate(self, item: StrictExportSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictExportSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictExportSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_export_slot_validator() -> StrictExportSlotValidator:
    return StrictExportSlotValidator(
        rules=[StrictExportSlotPinnedGuardRule(limit=3.6), StrictExportSlotRequiredRegionRule(message="strict export slot needs this field"), StrictExportSlotRequiredCodeRule(message="strict export slot needs this field"), StrictExportSlotLabelLengthRule(max_length=255)],
    )


class StrictExportSlotStore(Protocol):
    """Keeps strict export slots by code."""

    def find(self, code: str) -> StrictExportSlot | None: ...

    def save(self, item: StrictExportSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictExportSlot]: ...


@dataclass
class MemoryStrictExportSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictExportSlot]
    order: list[str]

    def find(self, code: str) -> StrictExportSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictExportSlot) -> None:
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

    def list(self) -> list[StrictExportSlot]:
        out: list[StrictExportSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_export_slot_store() -> StrictExportSlotStore:
    return MemoryStrictExportSlotStore(items={}, order=[])


@dataclass
class CachedStrictExportSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictExportSlotStore
    entries: dict[str, StrictExportSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictExportSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictExportSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictExportSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictExportSlot]:
        return self.inner.list()


def new_cached_strict_export_slot_store(
    inner: MemoryStrictExportSlotStore,
    ttl: int,
    clock: Clock,
) -> StrictExportSlotStore:
    return CachedStrictExportSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StrictExportSlotQuery:
    """Selects strict export slots. Empty fields match all."""

    region: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictExportSlot) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictExportSlot]) -> list[StrictExportSlot]:
        matched: list[StrictExportSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_export_slots(store: StrictExportSlotStore, query: StrictExportSlotQuery) -> list[StrictExportSlot]:
    return query.apply(store.list())


@dataclass
class StrictExportSlotView:
    """How screens and exports show a strict export slot."""

    code: str
    title: str
    label: str
    pinned: str
    region: str
    partition: str
    amount_text: str
    status_label: str


def to_strict_export_slot_view(item: StrictExportSlot) -> StrictExportSlotView:
    return StrictExportSlotView(
        code=item.code,
        title=truncate(item.title, 120),
        label=truncate(item.label, 40),
        pinned=f"{item.pinned}",
        region=item.region,
        partition=item.partition,
        amount_text=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_strict_export_slot_views(items: list[StrictExportSlot]) -> list[StrictExportSlotView]:
    views: list[StrictExportSlotView] = []
    for item in items:
        views.append(to_strict_export_slot_view(item))
    return views


def sum_strict_export_slot_view(view: StrictExportSlotView) -> float:
    parsed_amount = float(view.amount_text)
    return parsed_amount


@dataclass
class StrictExportSlotManager:
    """Moves strict export slots through their life cycle and keeps a journal of what it did."""

    store: StrictExportSlotStore
    validator: StrictExportSlotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict export slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictExportSlotStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict export slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictExportSlotStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_strict_export_slot_manager(store: StrictExportSlotStore, clock: Clock) -> StrictExportSlotManager:
    return StrictExportSlotManager(
        store=store,
        validator=default_strict_export_slot_validator(),
        clock=clock,
        journal=[],
    )


def strict_export_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 37019.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 37019.0:
            break
        spent += amount
        accepted += 1
    return accepted


def strict_export_slot_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_strict_cell_run_budgets_for_slot(items: list[StrictCellRunBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_strict_export_slots_from_budget(items: list[StrictCellRunBudget]) -> list[StrictExportSlot]:
    out: list[StrictExportSlot] = []
    for item in items:
        derived = new_strict_export_slot(item.code + "-copy", item.label())
        out.append(derived)
    return out


def rank_strict_export_slot(item: StrictExportSlot) -> str:
    return classify_capped_cell_run_group(item.measured_value())
