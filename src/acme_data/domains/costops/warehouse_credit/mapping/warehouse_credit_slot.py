"""Warehouse credit slots: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WarehouseCreditSlotStatus(StrEnum):
    """Where a warehouse credit slot is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WarehouseCreditSlot:
    """One warehouse credit slot, with what the planners need to act on it."""

    code: str
    name: str
    quantity: int
    grace_days: int
    unit: str
    label: str
    approved: bool
    archived: bool
    checksum: str
    watermark: int
    status: WarehouseCreditSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditSlotStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditSlotStatus) -> bool:
        match self.status:
            case WarehouseCreditSlotStatus.IDLE:
                match next_:
                    case WarehouseCreditSlotStatus.WARMING:
                        return True
                return False
            case WarehouseCreditSlotStatus.WARMING:
                match next_:
                    case WarehouseCreditSlotStatus.READY | WarehouseCreditSlotStatus.DRAINING:
                        return True
                return False
            case WarehouseCreditSlotStatus.READY:
                return next_ == WarehouseCreditSlotStatus.DRAINING
            case WarehouseCreditSlotStatus.DRAINING:
                return next_ == WarehouseCreditSlotStatus.STOPPED
        return False

    def move_to(self, next_: WarehouseCreditSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'warehouse credit slot'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.grace_days) - float(self.watermark), 2)

    def copy(self) -> WarehouseCreditSlot:
        return WarehouseCreditSlot(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            grace_days=self.grace_days,
            unit=self.unit,
            label=self.label,
            approved=self.approved,
            archived=self.archived,
            checksum=self.checksum,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_warehouse_credit_slot(code: str, name: str) -> WarehouseCreditSlot:
    """Starts a warehouse credit slot in status idle."""
    return WarehouseCreditSlot(
        code=code,
        name=name,
        quantity=0,
        grace_days=0,
        unit="",
        label="",
        approved=False,
        archived=False,
        checksum="",
        watermark=0,
        status=WarehouseCreditSlotStatus.IDLE,
    )


class WarehouseCreditSlotRule(Protocol):
    """A rule a warehouse credit slot must pass. Check returns its problems, or none."""

    def check(self, item: WarehouseCreditSlot) -> list[str]: ...


@dataclass
class WarehouseCreditSlotApprovedGuardRule:
    limit: int

    def check(self, item: WarehouseCreditSlot) -> list[str]:
        if item.approved and item.quantity > self.limit:
            return [f"quantity {item.quantity} exceeds {self.limit} while approved"]
        return []


@dataclass
class WarehouseCreditSlotGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: WarehouseCreditSlot) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WarehouseCreditSlotWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: WarehouseCreditSlot) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WarehouseCreditSlotRequiredUnitRule:
    message: str

    def check(self, item: WarehouseCreditSlot) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditSlotRequiredCodeRule:
    message: str

    def check(self, item: WarehouseCreditSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditSlotCodePrefixRule:
    prefix: str

    def check(self, item: WarehouseCreditSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WarehouseCreditSlotValidator:
    """Runs every rule of a warehouse credit slot."""

    rules: list[WarehouseCreditSlotRule]

    def validate(self, item: WarehouseCreditSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WarehouseCreditSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WarehouseCreditSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_warehouse_credit_slot_validator() -> WarehouseCreditSlotValidator:
    return WarehouseCreditSlotValidator(
        rules=[WarehouseCreditSlotApprovedGuardRule(limit=32), WarehouseCreditSlotGraceDaysRangeRule(min=1000, max=86400), WarehouseCreditSlotWatermarkRangeRule(min=16, max=86400), WarehouseCreditSlotRequiredUnitRule(message="warehouse credit slot needs a value"), WarehouseCreditSlotRequiredCodeRule(message="warehouse credit slot needs a value"), WarehouseCreditSlotCodePrefixRule(prefix="Q")],
    )


class WarehouseCreditSlotStore(Protocol):
    """Keeps warehouse credit slots by code."""

    def find(self, code: str) -> WarehouseCreditSlot | None: ...

    def save(self, item: WarehouseCreditSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WarehouseCreditSlot]: ...


@dataclass
class MemoryWarehouseCreditSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WarehouseCreditSlot]
    order: list[str]

    def find(self, code: str) -> WarehouseCreditSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WarehouseCreditSlot) -> None:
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

    def list(self) -> list[WarehouseCreditSlot]:
        out: list[WarehouseCreditSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_warehouse_credit_slot_store() -> WarehouseCreditSlotStore:
    return MemoryWarehouseCreditSlotStore(items={}, order=[])


@dataclass
class CachedWarehouseCreditSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWarehouseCreditSlotStore
    entries: dict[str, WarehouseCreditSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WarehouseCreditSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WarehouseCreditSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WarehouseCreditSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WarehouseCreditSlot]:
        return self.inner.list()


def new_cached_warehouse_credit_slot_store(
    inner: MemoryWarehouseCreditSlotStore,
    ttl: int,
    clock: Clock,
) -> WarehouseCreditSlotStore:
    return CachedWarehouseCreditSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WarehouseCreditSlotQuery:
    """Selects warehouse credit slots. Empty fields match all."""

    unit: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: WarehouseCreditSlot) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WarehouseCreditSlot]) -> list[WarehouseCreditSlot]:
        matched: list[WarehouseCreditSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_warehouse_credit_slots(
    store: WarehouseCreditSlotStore,
    query: WarehouseCreditSlotQuery,
) -> list[WarehouseCreditSlot]:
    return query.apply(store.list())


@dataclass
class WarehouseCreditSlotReport:
    """Totals of warehouse credit slots by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_warehouse_credit_slot_report(
    title: str,
    items: list[WarehouseCreditSlot],
    clock: Clock,
) -> WarehouseCreditSlotReport:
    groups: dict[str, list[WarehouseCreditSlot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WarehouseCreditSlot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return WarehouseCreditSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WarehouseCreditSlotManager:
    """Moves warehouse credit slots through their life cycle and keeps a journal of what it did."""

    store: WarehouseCreditSlotStore
    validator: WarehouseCreditSlotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(WarehouseCreditSlotStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WarehouseCreditSlotStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_warehouse_credit_slot_manager(store: WarehouseCreditSlotStore, clock: Clock) -> WarehouseCreditSlotManager:
    return WarehouseCreditSlotManager(
        store=store,
        validator=default_warehouse_credit_slot_validator(),
        clock=clock,
        journal=[],
    )


def warehouse_credit_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def warehouse_credit_slot_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
