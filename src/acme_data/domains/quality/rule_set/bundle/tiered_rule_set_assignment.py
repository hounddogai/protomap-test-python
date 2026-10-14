"""Tiered rule set assignments: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class TieredRuleSetAssignmentStatus(StrEnum):
    """Where a tiered rule set assignment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TieredRuleSetAssignment:
    """A tiered rule set assignment as the rule set team keeps it."""

    code: str
    label: str
    visible: bool
    expires_at: int
    pinned: bool
    status: TieredRuleSetAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredRuleSetAssignmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TieredRuleSetAssignmentStatus) -> bool:
        match self.status:
            case TieredRuleSetAssignmentStatus.PROPOSED:
                return next_ == TieredRuleSetAssignmentStatus.APPROVED
            case TieredRuleSetAssignmentStatus.APPROVED:
                match next_:
                    case TieredRuleSetAssignmentStatus.REJECTED:
                        return True
                return False
            case TieredRuleSetAssignmentStatus.REJECTED:
                match next_:
                    case TieredRuleSetAssignmentStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: TieredRuleSetAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered rule set assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return float(self.expires_at)

    def copy(self) -> TieredRuleSetAssignment:
        return TieredRuleSetAssignment(
            code=self.code,
            label=self.label,
            visible=self.visible,
            expires_at=self.expires_at,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tiered_rule_set_assignment(code: str, label: str) -> TieredRuleSetAssignment:
    """Starts a tiered rule set assignment in status proposed."""
    return TieredRuleSetAssignment(
        code=code,
        label=label,
        visible=False,
        expires_at=0,
        pinned=False,
        status=TieredRuleSetAssignmentStatus.PROPOSED,
    )


class TieredRuleSetAssignmentRule(Protocol):
    """A rule a tiered rule set assignment must pass. Check returns its problems, or none."""

    def check(self, item: TieredRuleSetAssignment) -> list[str]: ...


@dataclass
class TieredRuleSetAssignmentRequiredLabelRule:
    message: str

    def check(self, item: TieredRuleSetAssignment) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredRuleSetAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: TieredRuleSetAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredRuleSetAssignmentRequiredCodeRule:
    message: str

    def check(self, item: TieredRuleSetAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredRuleSetAssignmentLabelLengthRule:
    max_length: int

    def check(self, item: TieredRuleSetAssignment) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredRuleSetAssignmentValidator:
    """Runs every rule of a tiered rule set assignment."""

    rules: list[TieredRuleSetAssignmentRule]

    def validate(self, item: TieredRuleSetAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredRuleSetAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredRuleSetAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_rule_set_assignment_validator() -> TieredRuleSetAssignmentValidator:
    return TieredRuleSetAssignmentValidator(
        rules=[TieredRuleSetAssignmentRequiredLabelRule(message="tiered rule set assignment needs a value"), TieredRuleSetAssignmentCodeLengthRule(max_length=3600), TieredRuleSetAssignmentRequiredCodeRule(message="tiered rule set assignment needs this field"), TieredRuleSetAssignmentLabelLengthRule(max_length=64)],
    )


class TieredRuleSetAssignmentStore(Protocol):
    """Keeps tiered rule set assignments by code."""

    def find(self, code: str) -> TieredRuleSetAssignment | None: ...

    def save(self, item: TieredRuleSetAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredRuleSetAssignment]: ...


@dataclass
class MemoryTieredRuleSetAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredRuleSetAssignment]
    order: list[str]

    def find(self, code: str) -> TieredRuleSetAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredRuleSetAssignment) -> None:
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

    def list(self) -> list[TieredRuleSetAssignment]:
        out: list[TieredRuleSetAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_rule_set_assignment_store() -> TieredRuleSetAssignmentStore:
    return MemoryTieredRuleSetAssignmentStore(items={}, order=[])


@dataclass
class CachedTieredRuleSetAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredRuleSetAssignmentStore
    entries: dict[str, TieredRuleSetAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredRuleSetAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredRuleSetAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredRuleSetAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredRuleSetAssignment]:
        return self.inner.list()


def new_cached_tiered_rule_set_assignment_store(
    inner: MemoryTieredRuleSetAssignmentStore,
    ttl: int,
    clock: Clock,
) -> TieredRuleSetAssignmentStore:
    return CachedTieredRuleSetAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredRuleSetAssignmentQuery:
    """Selects tiered rule set assignments. Empty fields match all."""

    label: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredRuleSetAssignment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredRuleSetAssignment]) -> list[TieredRuleSetAssignment]:
        matched: list[TieredRuleSetAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_rule_set_assignments(
    store: TieredRuleSetAssignmentStore,
    query: TieredRuleSetAssignmentQuery,
) -> list[TieredRuleSetAssignment]:
    return query.apply(store.list())


@dataclass
class TieredRuleSetAssignmentCoordinator:
    """Moves tiered rule set assignments through their life cycle and keeps a journal of what it did."""

    store: TieredRuleSetAssignmentStore
    validator: TieredRuleSetAssignmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered rule set assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredRuleSetAssignmentStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered rule set assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredRuleSetAssignmentStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_tiered_rule_set_assignment_coordinator(
    store: TieredRuleSetAssignmentStore,
    clock: Clock,
) -> TieredRuleSetAssignmentCoordinator:
    return TieredRuleSetAssignmentCoordinator(
        store=store,
        validator=default_tiered_rule_set_assignment_validator(),
        clock=clock,
        journal=[],
    )


def merge_tiered_rule_set_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_rule_set_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.73
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def tiered_rule_set_assignment_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
