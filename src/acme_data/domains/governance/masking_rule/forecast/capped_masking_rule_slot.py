"""Capped masking rule slots: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class CappedMaskingRuleSlotStatus(StrEnum):
    """Where a capped masking rule slot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedMaskingRuleSlot:
    """One capped masking rule slot, with what the planners need to act on it."""

    code: str
    label: str
    ceiling: float
    grace_days: int
    name: str
    status: CappedMaskingRuleSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedMaskingRuleSlotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedMaskingRuleSlotStatus) -> bool:
        match self.status:
            case CappedMaskingRuleSlotStatus.DRAFT:
                match next_:
                    case CappedMaskingRuleSlotStatus.ACTIVE | CappedMaskingRuleSlotStatus.SUSPENDED:
                        return True
                return False
            case CappedMaskingRuleSlotStatus.PENDING:
                return next_ == CappedMaskingRuleSlotStatus.SUSPENDED
            case CappedMaskingRuleSlotStatus.ACTIVE:
                match next_:
                    case CappedMaskingRuleSlotStatus.SUSPENDED:
                        return True
                return False
            case CappedMaskingRuleSlotStatus.SUSPENDED:
                return next_ == CappedMaskingRuleSlotStatus.CLOSED
        return False

    def move_to(self, next_: CappedMaskingRuleSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped masking rule slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_exposure(self) -> float:
        return round(float(self.grace_days) * self.ceiling, 2)

    def copy(self) -> CappedMaskingRuleSlot:
        return CappedMaskingRuleSlot(
            code=self.code,
            label=self.label,
            ceiling=self.ceiling,
            grace_days=self.grace_days,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_capped_masking_rule_slot(code: str, label: str) -> CappedMaskingRuleSlot:
    """Starts a capped masking rule slot in status draft."""
    return CappedMaskingRuleSlot(
        code=code,
        label=label,
        ceiling=0.0,
        grace_days=0,
        name="",
        status=CappedMaskingRuleSlotStatus.DRAFT,
    )


class CappedMaskingRuleSlotRule(Protocol):
    """A rule a capped masking rule slot must pass. Check returns its problems, or none."""

    def check(self, item: CappedMaskingRuleSlot) -> list[str]: ...


@dataclass
class CappedMaskingRuleSlotNameLengthRule:
    max_length: int

    def check(self, item: CappedMaskingRuleSlot) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedMaskingRuleSlotCeilingRangeRule:
    min: float
    max: float

    def check(self, item: CappedMaskingRuleSlot) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedMaskingRuleSlotCodePrefixRule:
    prefix: str

    def check(self, item: CappedMaskingRuleSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedMaskingRuleSlotLabelLengthRule:
    max_length: int

    def check(self, item: CappedMaskingRuleSlot) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedMaskingRuleSlotAllowedNameRule:
    allowed: list[str]

    def check(self, item: CappedMaskingRuleSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is stale"]
        return []


@dataclass
class CappedMaskingRuleSlotValidator:
    """Runs every rule of a capped masking rule slot."""

    rules: list[CappedMaskingRuleSlotRule]

    def validate(self, item: CappedMaskingRuleSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedMaskingRuleSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedMaskingRuleSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_masking_rule_slot_validator() -> CappedMaskingRuleSlotValidator:
    return CappedMaskingRuleSlotValidator(
        rules=[CappedMaskingRuleSlotNameLengthRule(max_length=86400), CappedMaskingRuleSlotCeilingRangeRule(min=4.0, max=4818.7), CappedMaskingRuleSlotCodePrefixRule(prefix="X"), CappedMaskingRuleSlotLabelLengthRule(max_length=86400), CappedMaskingRuleSlotAllowedNameRule(allowed=["primary"])],
    )


class CappedMaskingRuleSlotStore(Protocol):
    """Keeps capped masking rule slots by code."""

    def find(self, code: str) -> CappedMaskingRuleSlot | None: ...

    def save(self, item: CappedMaskingRuleSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedMaskingRuleSlot]: ...


@dataclass
class MemoryCappedMaskingRuleSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedMaskingRuleSlot]
    order: list[str]

    def find(self, code: str) -> CappedMaskingRuleSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedMaskingRuleSlot) -> None:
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

    def list(self) -> list[CappedMaskingRuleSlot]:
        out: list[CappedMaskingRuleSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_masking_rule_slot_store() -> CappedMaskingRuleSlotStore:
    return MemoryCappedMaskingRuleSlotStore(items={}, order=[])


@dataclass
class CachedCappedMaskingRuleSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedMaskingRuleSlotStore
    entries: dict[str, CappedMaskingRuleSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedMaskingRuleSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedMaskingRuleSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedMaskingRuleSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedMaskingRuleSlot]:
        return self.inner.list()


def new_cached_capped_masking_rule_slot_store(
    inner: MemoryCappedMaskingRuleSlotStore,
    ttl: int,
    clock: Clock,
) -> CappedMaskingRuleSlotStore:
    return CachedCappedMaskingRuleSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedMaskingRuleSlotQuery:
    """Selects capped masking rule slots. Empty fields match all."""

    label: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedMaskingRuleSlot) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedMaskingRuleSlot]) -> list[CappedMaskingRuleSlot]:
        matched: list[CappedMaskingRuleSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_masking_rule_slots(
    store: CappedMaskingRuleSlotStore,
    query: CappedMaskingRuleSlotQuery,
) -> list[CappedMaskingRuleSlot]:
    return query.apply(store.list())


@dataclass
class CappedMaskingRuleSlotDesk:
    """Moves capped masking rule slots through their life cycle and keeps a journal of what it did."""

    store: CappedMaskingRuleSlotStore
    validator: CappedMaskingRuleSlotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped masking rule slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedMaskingRuleSlotStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped masking rule slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedMaskingRuleSlotStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_capped_masking_rule_slot_desk(store: CappedMaskingRuleSlotStore, clock: Clock) -> CappedMaskingRuleSlotDesk:
    return CappedMaskingRuleSlotDesk(
        store=store,
        validator=default_capped_masking_rule_slot_validator(),
        clock=clock,
        journal=[],
    )


def capped_masking_rule_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 22356.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 22356.0:
            break
        spent += amount
        accepted += 1
    return accepted


def capped_masking_rule_slot_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def capped_masking_rule_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def capped_masking_rule_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600
