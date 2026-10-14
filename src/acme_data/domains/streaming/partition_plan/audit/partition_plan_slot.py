"""Partition plan slots: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class PartitionPlanSlotStatus(StrEnum):
    """Where a partition plan slot is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PartitionPlanSlot:
    """A partition plan slot. Its code is unique within a tenant."""

    code: str
    title: str
    owner_id: str
    segment: str
    discount: float
    column: str
    checksum: str
    status: PartitionPlanSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanSlotStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanSlotStatus) -> bool:
        match self.status:
            case PartitionPlanSlotStatus.PROPOSED:
                match next_:
                    case PartitionPlanSlotStatus.WITHDRAWN:
                        return True
                return False
            case PartitionPlanSlotStatus.APPROVED:
                match next_:
                    case PartitionPlanSlotStatus.REJECTED | PartitionPlanSlotStatus.WITHDRAWN:
                        return True
                return False
            case PartitionPlanSlotStatus.REJECTED:
                return next_ == PartitionPlanSlotStatus.WITHDRAWN
        return False

    def move_to(self, next_: PartitionPlanSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return self.discount

    def copy(self) -> PartitionPlanSlot:
        return PartitionPlanSlot(
            code=self.code,
            title=self.title,
            owner_id=self.owner_id,
            segment=self.segment,
            discount=self.discount,
            column=self.column,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_partition_plan_slot(code: str, title: str) -> PartitionPlanSlot:
    """Starts a partition plan slot in status proposed."""
    return PartitionPlanSlot(
        code=code,
        title=title,
        owner_id="",
        segment="",
        discount=0.0,
        column="",
        checksum="",
        status=PartitionPlanSlotStatus.PROPOSED,
    )


class PartitionPlanSlotRule(Protocol):
    """A rule a partition plan slot must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanSlot) -> list[str]: ...


@dataclass
class PartitionPlanSlotRequiredTitleRule:
    message: str

    def check(self, item: PartitionPlanSlot) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanSlotCodePrefixRule:
    prefix: str

    def check(self, item: PartitionPlanSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PartitionPlanSlotRequiredCodeRule:
    message: str

    def check(self, item: PartitionPlanSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanSlotRequiredOwnerIdRule:
    message: str

    def check(self, item: PartitionPlanSlot) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanSlotOwnerIdLengthRule:
    max_length: int

    def check(self, item: PartitionPlanSlot) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanSlotValidator:
    """Runs every rule of a partition plan slot."""

    rules: list[PartitionPlanSlotRule]

    def validate(self, item: PartitionPlanSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PartitionPlanSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_slot_validator() -> PartitionPlanSlotValidator:
    return PartitionPlanSlotValidator(
        rules=[PartitionPlanSlotRequiredTitleRule(message="partition plan slot needs an entry"), PartitionPlanSlotCodePrefixRule(prefix="OPS"), PartitionPlanSlotRequiredCodeRule(message="partition plan slot needs a value"), PartitionPlanSlotRequiredOwnerIdRule(message="partition plan slot needs an entry"), PartitionPlanSlotOwnerIdLengthRule(max_length=120)],
    )


class PartitionPlanSlotStore(Protocol):
    """Keeps partition plan slots by code."""

    def find(self, code: str) -> PartitionPlanSlot | None: ...

    def save(self, item: PartitionPlanSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PartitionPlanSlot]: ...


@dataclass
class MemoryPartitionPlanSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PartitionPlanSlot]
    order: list[str]

    def find(self, code: str) -> PartitionPlanSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PartitionPlanSlot) -> None:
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

    def list(self) -> list[PartitionPlanSlot]:
        out: list[PartitionPlanSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_partition_plan_slot_store() -> PartitionPlanSlotStore:
    return MemoryPartitionPlanSlotStore(items={}, order=[])


@dataclass
class CachedPartitionPlanSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPartitionPlanSlotStore
    entries: dict[str, PartitionPlanSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PartitionPlanSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PartitionPlanSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PartitionPlanSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PartitionPlanSlot]:
        return self.inner.list()


def new_cached_partition_plan_slot_store(
    inner: MemoryPartitionPlanSlotStore,
    ttl: int,
    clock: Clock,
) -> PartitionPlanSlotStore:
    return CachedPartitionPlanSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PartitionPlanSlotQuery:
    """Selects partition plan slots. Empty fields match all."""

    segment: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: PartitionPlanSlot) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PartitionPlanSlot]) -> list[PartitionPlanSlot]:
        matched: list[PartitionPlanSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_partition_plan_slots(
    store: PartitionPlanSlotStore,
    query: PartitionPlanSlotQuery,
) -> list[PartitionPlanSlot]:
    return query.apply(store.list())


@dataclass
class PartitionPlanSlotView:
    """How screens and exports show a partition plan slot."""

    code: str
    title: str
    owner_id: str
    segment: str
    discount: str
    column_text: str
    checksum_text: str
    status_label: str


def to_partition_plan_slot_view(item: PartitionPlanSlot) -> PartitionPlanSlotView:
    return PartitionPlanSlotView(
        code=item.code,
        title=truncate(item.title, 64),
        owner_id=item.owner_id,
        segment=item.segment,
        discount=format(item.discount, ".2f"),
        column_text=truncate(item.column, 120),
        checksum_text=truncate(item.checksum, 40),
        status_label=f"{item.status}".upper(),
    )


def to_partition_plan_slot_views(items: list[PartitionPlanSlot]) -> list[PartitionPlanSlotView]:
    views: list[PartitionPlanSlotView] = []
    for item in items:
        views.append(to_partition_plan_slot_view(item))
    return views


def sum_partition_plan_slot_view(view: PartitionPlanSlotView) -> float:
    parsed_discount = float(view.discount)
    return parsed_discount


@dataclass
class PartitionPlanSlotWorkflow:
    """Moves partition plan slots through their life cycle and keeps a journal of what it did."""

    store: PartitionPlanSlotStore
    validator: PartitionPlanSlotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(PartitionPlanSlotStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PartitionPlanSlotStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_partition_plan_slot_workflow(store: PartitionPlanSlotStore, clock: Clock) -> PartitionPlanSlotWorkflow:
    return PartitionPlanSlotWorkflow(
        store=store,
        validator=default_partition_plan_slot_validator(),
        clock=clock,
        journal=[],
    )


def classify_partition_plan_slot(score: float) -> str:
    """Names the band a partition plan slot score falls in."""
    if score < 12.4:
        return "ok"
    if score < 45.7:
        return "low"
    if score < 79.0:
        return "elevated"
    if score < 80.0:
        return "watch"
    return "minimal"


def partition_plan_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.72
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def partition_plan_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60
