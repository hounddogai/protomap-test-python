"""Regional purpose snapshots: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class RegionalPurposeSnapshotStatus(StrEnum):
    """Where a regional purpose snapshot is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalPurposeSnapshot:
    """One regional purpose snapshot, with what the planners need to act on it."""

    code: str
    label: str
    model_id: str
    maximum: float
    starts_at: int
    status: RegionalPurposeSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalPurposeSnapshotStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalPurposeSnapshotStatus) -> bool:
        match self.status:
            case RegionalPurposeSnapshotStatus.NEW:
                match next_:
                    case RegionalPurposeSnapshotStatus.FAILED:
                        return True
                return False
            case RegionalPurposeSnapshotStatus.QUEUED:
                match next_:
                    case RegionalPurposeSnapshotStatus.RUNNING:
                        return True
                return False
            case RegionalPurposeSnapshotStatus.RUNNING:
                return next_ == RegionalPurposeSnapshotStatus.FAILED
            case RegionalPurposeSnapshotStatus.DONE:
                match next_:
                    case RegionalPurposeSnapshotStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalPurposeSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional purpose snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_load(self) -> float:
        return round(float(self.starts_at) - self.maximum, 2)

    def copy(self) -> RegionalPurposeSnapshot:
        return RegionalPurposeSnapshot(
            code=self.code,
            label=self.label,
            model_id=self.model_id,
            maximum=self.maximum,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_purpose_snapshot(code: str, label: str) -> RegionalPurposeSnapshot:
    """Starts a regional purpose snapshot in status new."""
    return RegionalPurposeSnapshot(
        code=code,
        label=label,
        model_id="",
        maximum=0.0,
        starts_at=0,
        status=RegionalPurposeSnapshotStatus.NEW,
    )


class RegionalPurposeSnapshotRule(Protocol):
    """A rule a regional purpose snapshot must pass. Check returns its problems, or none."""

    def check(self, item: RegionalPurposeSnapshot) -> list[str]: ...


@dataclass
class RegionalPurposeSnapshotMaximumRangeRule:
    min: float
    max: float

    def check(self, item: RegionalPurposeSnapshot) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalPurposeSnapshotRequiredModelIdRule:
    message: str

    def check(self, item: RegionalPurposeSnapshot) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalPurposeSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: RegionalPurposeSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalPurposeSnapshotStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: RegionalPurposeSnapshot) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class RegionalPurposeSnapshotRequiredCodeRule:
    message: str

    def check(self, item: RegionalPurposeSnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalPurposeSnapshotValidator:
    """Runs every rule of a regional purpose snapshot."""

    rules: list[RegionalPurposeSnapshotRule]

    def validate(self, item: RegionalPurposeSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalPurposeSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalPurposeSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_purpose_snapshot_validator() -> RegionalPurposeSnapshotValidator:
    return RegionalPurposeSnapshotValidator(
        rules=[RegionalPurposeSnapshotMaximumRangeRule(min=6.9, max=2288.2), RegionalPurposeSnapshotRequiredModelIdRule(message="regional purpose snapshot needs this field"), RegionalPurposeSnapshotCodeLengthRule(max_length=64), RegionalPurposeSnapshotStartsAtRangeRule(min=16, max=32), RegionalPurposeSnapshotRequiredCodeRule(message="regional purpose snapshot needs this field")],
    )


class RegionalPurposeSnapshotStore(Protocol):
    """Keeps regional purpose snapshots by code."""

    def find(self, code: str) -> RegionalPurposeSnapshot | None: ...

    def save(self, item: RegionalPurposeSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalPurposeSnapshot]: ...


@dataclass
class MemoryRegionalPurposeSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalPurposeSnapshot]
    order: list[str]

    def find(self, code: str) -> RegionalPurposeSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalPurposeSnapshot) -> None:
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

    def list(self) -> list[RegionalPurposeSnapshot]:
        out: list[RegionalPurposeSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_purpose_snapshot_store() -> RegionalPurposeSnapshotStore:
    return MemoryRegionalPurposeSnapshotStore(items={}, order=[])


@dataclass
class CachedRegionalPurposeSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalPurposeSnapshotStore
    entries: dict[str, RegionalPurposeSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalPurposeSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalPurposeSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalPurposeSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalPurposeSnapshot]:
        return self.inner.list()


def new_cached_regional_purpose_snapshot_store(
    inner: MemoryRegionalPurposeSnapshotStore,
    ttl: int,
    clock: Clock,
) -> RegionalPurposeSnapshotStore:
    return CachedRegionalPurposeSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalPurposeSnapshotQuery:
    """Selects regional purpose snapshots. Empty fields match all."""

    label: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalPurposeSnapshot) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalPurposeSnapshot]) -> list[RegionalPurposeSnapshot]:
        matched: list[RegionalPurposeSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_purpose_snapshots(
    store: RegionalPurposeSnapshotStore,
    query: RegionalPurposeSnapshotQuery,
) -> list[RegionalPurposeSnapshot]:
    return query.apply(store.list())


@dataclass
class RegionalPurposeSnapshotView:
    """How screens and exports show a regional purpose snapshot."""

    code: str
    label_text: str
    model_id: str
    maximum: str
    starts_at_text: str
    status_label: str


def to_regional_purpose_snapshot_view(item: RegionalPurposeSnapshot) -> RegionalPurposeSnapshotView:
    return RegionalPurposeSnapshotView(
        code=item.code,
        label_text=item.label,
        model_id=item.model_id,
        maximum=format(item.maximum, ".2f"),
        starts_at_text=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_regional_purpose_snapshot_views(items: list[RegionalPurposeSnapshot]) -> list[RegionalPurposeSnapshotView]:
    views: list[RegionalPurposeSnapshotView] = []
    for item in items:
        views.append(to_regional_purpose_snapshot_view(item))
    return views


def sum_regional_purpose_snapshot_view(view: RegionalPurposeSnapshotView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_starts_at = int(view.starts_at_text)
    return parsed_maximum + float(parsed_starts_at)


@dataclass
class RegionalPurposeSnapshotDesk:
    """Moves regional purpose snapshots through their life cycle and keeps a journal of what it did."""

    store: RegionalPurposeSnapshotStore
    validator: RegionalPurposeSnapshotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional purpose snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalPurposeSnapshotStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional purpose snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalPurposeSnapshotStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_regional_purpose_snapshot_desk(
    store: RegionalPurposeSnapshotStore,
    clock: Clock,
) -> RegionalPurposeSnapshotDesk:
    return RegionalPurposeSnapshotDesk(
        store=store,
        validator=default_regional_purpose_snapshot_validator(),
        clock=clock,
        journal=[],
    )


def regional_purpose_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def regional_purpose_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 62326.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 62326.0:
            break
        spent += amount
        accepted += 1
    return accepted


def regional_purpose_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.36
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
