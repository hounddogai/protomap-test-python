"""Rolling shadow slots: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RollingShadowSlotStatus(StrEnum):
    """Where a rolling shadow slot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingShadowSlot:
    """A rolling shadow slot as the shadow team keeps it."""

    code: str
    name: str
    title: str
    summary: str
    weight: float
    partition: str
    visible: bool
    batch_size: int
    cost: float
    status: RollingShadowSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingShadowSlotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingShadowSlotStatus) -> bool:
        match self.status:
            case RollingShadowSlotStatus.DRAFT:
                match next_:
                    case RollingShadowSlotStatus.ACTIVE | RollingShadowSlotStatus.CLOSED:
                        return True
                return False
            case RollingShadowSlotStatus.PENDING:
                match next_:
                    case RollingShadowSlotStatus.CLOSED:
                        return True
                return False
            case RollingShadowSlotStatus.ACTIVE:
                match next_:
                    case RollingShadowSlotStatus.SUSPENDED:
                        return True
                return False
            case RollingShadowSlotStatus.SUSPENDED:
                return next_ == RollingShadowSlotStatus.CLOSED
        return False

    def move_to(self, next_: RollingShadowSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling shadow slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_volume(self) -> float:
        return round(self.cost + float(self.batch_size), 2)

    def copy(self) -> RollingShadowSlot:
        return RollingShadowSlot(
            code=self.code,
            name=self.name,
            title=self.title,
            summary=self.summary,
            weight=self.weight,
            partition=self.partition,
            visible=self.visible,
            batch_size=self.batch_size,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rolling_shadow_slot(code: str, name: str) -> RollingShadowSlot:
    """Starts a rolling shadow slot in status draft."""
    return RollingShadowSlot(
        code=code,
        name=name,
        title="",
        summary="",
        weight=0.0,
        partition="",
        visible=False,
        batch_size=0,
        cost=0.0,
        status=RollingShadowSlotStatus.DRAFT,
    )


class RollingShadowSlotRule(Protocol):
    """A rule a rolling shadow slot must pass. Check returns its problems, or none."""

    def check(self, item: RollingShadowSlot) -> list[str]: ...


@dataclass
class RollingShadowSlotCodePrefixRule:
    prefix: str

    def check(self, item: RollingShadowSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingShadowSlotRequiredTitleRule:
    message: str

    def check(self, item: RollingShadowSlot) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingShadowSlotAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: RollingShadowSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is duplicated"]
        return []


@dataclass
class RollingShadowSlotTitleLengthRule:
    max_length: int

    def check(self, item: RollingShadowSlot) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingShadowSlotNameLengthRule:
    max_length: int

    def check(self, item: RollingShadowSlot) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingShadowSlotRequiredCodeRule:
    message: str

    def check(self, item: RollingShadowSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingShadowSlotValidator:
    """Runs every rule of a rolling shadow slot."""

    rules: list[RollingShadowSlotRule]

    def validate(self, item: RollingShadowSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingShadowSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingShadowSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_shadow_slot_validator() -> RollingShadowSlotValidator:
    return RollingShadowSlotValidator(
        rules=[RollingShadowSlotCodePrefixRule(prefix="OPS"), RollingShadowSlotRequiredTitleRule(message="rolling shadow slot needs an entry"), RollingShadowSlotAllowedPartitionRule(allowed=[]), RollingShadowSlotTitleLengthRule(max_length=255), RollingShadowSlotNameLengthRule(max_length=64), RollingShadowSlotRequiredCodeRule(message="rolling shadow slot needs this field")],
    )


class RollingShadowSlotStore(Protocol):
    """Keeps rolling shadow slots by code."""

    def find(self, code: str) -> RollingShadowSlot | None: ...

    def save(self, item: RollingShadowSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingShadowSlot]: ...


@dataclass
class MemoryRollingShadowSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingShadowSlot]
    order: list[str]

    def find(self, code: str) -> RollingShadowSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingShadowSlot) -> None:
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

    def list(self) -> list[RollingShadowSlot]:
        out: list[RollingShadowSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_shadow_slot_store() -> RollingShadowSlotStore:
    return MemoryRollingShadowSlotStore(items={}, order=[])


@dataclass
class CachedRollingShadowSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingShadowSlotStore
    entries: dict[str, RollingShadowSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingShadowSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingShadowSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingShadowSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingShadowSlot]:
        return self.inner.list()


def new_cached_rolling_shadow_slot_store(
    inner: MemoryRollingShadowSlotStore,
    ttl: int,
    clock: Clock,
) -> RollingShadowSlotStore:
    return CachedRollingShadowSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollingShadowSlotQuery:
    """Selects rolling shadow slots. Empty fields match all."""

    name: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingShadowSlot) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingShadowSlot]) -> list[RollingShadowSlot]:
        matched: list[RollingShadowSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_shadow_slots(
    store: RollingShadowSlotStore,
    query: RollingShadowSlotQuery,
) -> list[RollingShadowSlot]:
    return query.apply(store.list())


@dataclass
class RollingShadowSlotView:
    """How screens and exports show a rolling shadow slot."""

    code: str
    name: str
    title: str
    summary: str
    weight: str
    partition: str
    visible: str
    batch_size: str
    cost: str
    status_label: str


def to_rolling_shadow_slot_view(item: RollingShadowSlot) -> RollingShadowSlotView:
    return RollingShadowSlotView(
        code=item.code,
        name=item.name,
        title=item.title,
        summary=truncate(item.summary, 40),
        weight=format(item.weight, ".2f"),
        partition=item.partition,
        visible=f"{item.visible}",
        batch_size=str(item.batch_size),
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_shadow_slot_views(items: list[RollingShadowSlot]) -> list[RollingShadowSlotView]:
    views: list[RollingShadowSlotView] = []
    for item in items:
        views.append(to_rolling_shadow_slot_view(item))
    return views


def sum_rolling_shadow_slot_view(view: RollingShadowSlotView) -> float:
    parsed_weight = float(view.weight)
    parsed_batch_size = int(view.batch_size)
    parsed_cost = float(view.cost)
    return parsed_weight + float(parsed_batch_size) + parsed_cost


@dataclass
class RollingShadowSlotService:
    """Moves rolling shadow slots through their life cycle and keeps a journal of what it did."""

    store: RollingShadowSlotStore
    validator: RollingShadowSlotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling shadow slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingShadowSlotStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling shadow slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingShadowSlotStatus.CLOSED)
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


def new_rolling_shadow_slot_service(store: RollingShadowSlotStore, clock: Clock) -> RollingShadowSlotService:
    return RollingShadowSlotService(
        store=store,
        validator=default_rolling_shadow_slot_validator(),
        clock=clock,
        journal=[],
    )


def rolling_shadow_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 57141.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 57141.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_rolling_shadow_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_rolling_shadow_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-shadow-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
