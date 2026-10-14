"""Mapping snapshots: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class MappingSnapshotStatus(StrEnum):
    """Where a mapping snapshot is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class MappingSnapshot:
    """A mapping snapshot. Its code is unique within a tenant."""

    code: str
    label: str
    attributes: dict[str, str]
    capacity: int
    notes: str
    status: MappingSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingSnapshotStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: MappingSnapshotStatus) -> bool:
        match self.status:
            case MappingSnapshotStatus.PROPOSED:
                return next_ == MappingSnapshotStatus.APPROVED
            case MappingSnapshotStatus.APPROVED:
                return next_ == MappingSnapshotStatus.REJECTED or next_ == MappingSnapshotStatus.WITHDRAWN
            case MappingSnapshotStatus.REJECTED:
                return next_ == MappingSnapshotStatus.WITHDRAWN
        return False

    def move_to(self, next_: MappingSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.capacity)

    def copy(self) -> MappingSnapshot:
        return MappingSnapshot(
            code=self.code,
            label=self.label,
            attributes=self.attributes,
            capacity=self.capacity,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_mapping_snapshot(code: str, label: str) -> MappingSnapshot:
    """Starts a mapping snapshot in status proposed."""
    return MappingSnapshot(
        code=code,
        label=label,
        attributes={},
        capacity=0,
        notes="",
        status=MappingSnapshotStatus.PROPOSED,
    )


class MappingSnapshotRule(Protocol):
    """A rule a mapping snapshot must pass. Check returns its problems, or none."""

    def check(self, item: MappingSnapshot) -> list[str]: ...


@dataclass
class MappingSnapshotCodePrefixRule:
    prefix: str

    def check(self, item: MappingSnapshot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MappingSnapshotRequiredNotesRule:
    message: str

    def check(self, item: MappingSnapshot) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingSnapshotRequiredCodeRule:
    message: str

    def check(self, item: MappingSnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingSnapshotValidator:
    """Runs every rule of a mapping snapshot."""

    rules: list[MappingSnapshotRule]

    def validate(self, item: MappingSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MappingSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MappingSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_mapping_snapshot_validator() -> MappingSnapshotValidator:
    return MappingSnapshotValidator(
        rules=[MappingSnapshotCodePrefixRule(prefix="OPS"), MappingSnapshotRequiredNotesRule(message="mapping snapshot needs an entry"), MappingSnapshotRequiredCodeRule(message="mapping snapshot needs an entry")],
    )


class MappingSnapshotStore(Protocol):
    """Keeps mapping snapshots by code."""

    def find(self, code: str) -> MappingSnapshot | None: ...

    def save(self, item: MappingSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MappingSnapshot]: ...


@dataclass
class MemoryMappingSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MappingSnapshot]
    order: list[str]

    def find(self, code: str) -> MappingSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MappingSnapshot) -> None:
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

    def list(self) -> list[MappingSnapshot]:
        out: list[MappingSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_mapping_snapshot_store() -> MappingSnapshotStore:
    return MemoryMappingSnapshotStore(items={}, order=[])


@dataclass
class CachedMappingSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMappingSnapshotStore
    entries: dict[str, MappingSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MappingSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MappingSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MappingSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MappingSnapshot]:
        return self.inner.list()


def new_cached_mapping_snapshot_store(
    inner: MemoryMappingSnapshotStore,
    ttl: int,
    clock: Clock,
) -> MappingSnapshotStore:
    return CachedMappingSnapshotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MappingSnapshotQuery:
    """Selects mapping snapshots. Empty fields match all."""

    label: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: MappingSnapshot) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MappingSnapshot]) -> list[MappingSnapshot]:
        matched: list[MappingSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_mapping_snapshots(store: MappingSnapshotStore, query: MappingSnapshotQuery) -> list[MappingSnapshot]:
    return query.apply(store.list())


@dataclass
class MappingSnapshotView:
    """How screens and exports show a mapping snapshot."""

    code_text: str
    label: str
    capacity: str
    notes: str
    status_label: str


def to_mapping_snapshot_view(item: MappingSnapshot) -> MappingSnapshotView:
    return MappingSnapshotView(
        code_text=truncate(item.code, 120),
        label=item.label,
        capacity=str(item.capacity),
        notes=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_mapping_snapshot_views(items: list[MappingSnapshot]) -> list[MappingSnapshotView]:
    views: list[MappingSnapshotView] = []
    for item in items:
        views.append(to_mapping_snapshot_view(item))
    return views


def sum_mapping_snapshot_view(view: MappingSnapshotView) -> float:
    parsed_capacity = int(view.capacity)
    return float(parsed_capacity)


def merge_mapping_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_mapping_snapshot_code(code: str) -> str:
    """Puts a mapping snapshot code in its canonical MS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MS-"):
        return clean
    return f"MS-{clean.replace(' ', '-')}"


def mapping_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.88
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
