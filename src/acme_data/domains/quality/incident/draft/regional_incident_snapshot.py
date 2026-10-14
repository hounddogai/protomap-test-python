"""Regional incident snapshots: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class RegionalIncidentSnapshotStatus(StrEnum):
    """Where a regional incident snapshot is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalIncidentSnapshot:
    """One regional incident snapshot, with what the planners need to act on it."""

    code: str
    label: str
    quantity: int
    currency: str
    attributes: dict[str, str]
    status: RegionalIncidentSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalIncidentSnapshotStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalIncidentSnapshotStatus) -> bool:
        match self.status:
            case RegionalIncidentSnapshotStatus.NEW:
                match next_:
                    case RegionalIncidentSnapshotStatus.QUEUED | RegionalIncidentSnapshotStatus.DONE:
                        return True
                return False
            case RegionalIncidentSnapshotStatus.QUEUED:
                match next_:
                    case RegionalIncidentSnapshotStatus.DONE:
                        return True
                return False
            case RegionalIncidentSnapshotStatus.RUNNING:
                return next_ == RegionalIncidentSnapshotStatus.FAILED
            case RegionalIncidentSnapshotStatus.DONE:
                match next_:
                    case RegionalIncidentSnapshotStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalIncidentSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional incident snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'regional incident snapshot'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> RegionalIncidentSnapshot:
        return RegionalIncidentSnapshot(
            code=self.code,
            label=self.label,
            quantity=self.quantity,
            currency=self.currency,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_incident_snapshot(code: str, label: str) -> RegionalIncidentSnapshot:
    """Starts a regional incident snapshot in status new."""
    return RegionalIncidentSnapshot(
        code=code,
        label=label,
        quantity=0,
        currency="",
        attributes={},
        status=RegionalIncidentSnapshotStatus.NEW,
    )


class RegionalIncidentSnapshotRule(Protocol):
    """A rule a regional incident snapshot must pass. Check returns its problems, or none."""

    def check(self, item: RegionalIncidentSnapshot) -> list[str]: ...


@dataclass
class RegionalIncidentSnapshotRequiredCodeRule:
    message: str

    def check(self, item: RegionalIncidentSnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalIncidentSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: RegionalIncidentSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalIncidentSnapshotCurrencyLengthRule:
    max_length: int

    def check(self, item: RegionalIncidentSnapshot) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalIncidentSnapshotCodePrefixRule:
    prefix: str

    def check(self, item: RegionalIncidentSnapshot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalIncidentSnapshotRequiredCurrencyRule:
    message: str

    def check(self, item: RegionalIncidentSnapshot) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalIncidentSnapshotValidator:
    """Runs every rule of a regional incident snapshot."""

    rules: list[RegionalIncidentSnapshotRule]

    def validate(self, item: RegionalIncidentSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalIncidentSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalIncidentSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_incident_snapshot_validator() -> RegionalIncidentSnapshotValidator:
    return RegionalIncidentSnapshotValidator(
        rules=[RegionalIncidentSnapshotRequiredCodeRule(message="regional incident snapshot needs this field"), RegionalIncidentSnapshotCodeLengthRule(max_length=32), RegionalIncidentSnapshotCurrencyLengthRule(max_length=1000), RegionalIncidentSnapshotCodePrefixRule(prefix="Q"), RegionalIncidentSnapshotRequiredCurrencyRule(message="regional incident snapshot needs this field")],
    )


class RegionalIncidentSnapshotStore(Protocol):
    """Keeps regional incident snapshots by code."""

    def find(self, code: str) -> RegionalIncidentSnapshot | None: ...

    def save(self, item: RegionalIncidentSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalIncidentSnapshot]: ...


@dataclass
class MemoryRegionalIncidentSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalIncidentSnapshot]
    order: list[str]

    def find(self, code: str) -> RegionalIncidentSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalIncidentSnapshot) -> None:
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

    def list(self) -> list[RegionalIncidentSnapshot]:
        out: list[RegionalIncidentSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_incident_snapshot_store() -> RegionalIncidentSnapshotStore:
    return MemoryRegionalIncidentSnapshotStore(items={}, order=[])


@dataclass
class CachedRegionalIncidentSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalIncidentSnapshotStore
    entries: dict[str, RegionalIncidentSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalIncidentSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalIncidentSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalIncidentSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalIncidentSnapshot]:
        return self.inner.list()


def new_cached_regional_incident_snapshot_store(
    inner: MemoryRegionalIncidentSnapshotStore,
    ttl: int,
    clock: Clock,
) -> RegionalIncidentSnapshotStore:
    return CachedRegionalIncidentSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalIncidentSnapshotQuery:
    """Selects regional incident snapshots. Empty fields match all."""

    label: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalIncidentSnapshot) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalIncidentSnapshot]) -> list[RegionalIncidentSnapshot]:
        matched: list[RegionalIncidentSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_incident_snapshots(
    store: RegionalIncidentSnapshotStore,
    query: RegionalIncidentSnapshotQuery,
) -> list[RegionalIncidentSnapshot]:
    return query.apply(store.list())


@dataclass
class RegionalIncidentSnapshotWorkflow:
    """Moves regional incident snapshots through their life cycle and keeps a journal of what it did."""

    store: RegionalIncidentSnapshotStore
    validator: RegionalIncidentSnapshotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional incident snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalIncidentSnapshotStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional incident snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalIncidentSnapshotStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_regional_incident_snapshot_workflow(
    store: RegionalIncidentSnapshotStore,
    clock: Clock,
) -> RegionalIncidentSnapshotWorkflow:
    return RegionalIncidentSnapshotWorkflow(
        store=store,
        validator=default_regional_incident_snapshot_validator(),
        clock=clock,
        journal=[],
    )


def regional_incident_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.88
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def regional_incident_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 79039.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 79039.0:
            break
        spent += amount
        accepted += 1
    return accepted
