"""Regional view snapshots: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.entry_segment.weighted_cache_entry_milestone import (
    WeightedCacheEntryMilestone,
    weighted_cache_entry_milestone_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class RegionalViewSnapshotStatus(StrEnum):
    """Where a regional view snapshot is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalViewSnapshot:
    """A regional view snapshot. Its code is unique within a tenant."""

    code: str
    label: str
    score: float
    notes: str
    quantity: int
    external_ref: str
    reviewer: str
    version: int
    bytes_scanned: int
    null_ratio: float
    region: str
    status: RegionalViewSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalViewSnapshotStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalViewSnapshotStatus) -> bool:
        match self.status:
            case RegionalViewSnapshotStatus.IDLE:
                return next_ == RegionalViewSnapshotStatus.DRAINING or next_ == RegionalViewSnapshotStatus.STOPPED
            case RegionalViewSnapshotStatus.WARMING:
                match next_:
                    case RegionalViewSnapshotStatus.STOPPED:
                        return True
                return False
            case RegionalViewSnapshotStatus.READY:
                match next_:
                    case RegionalViewSnapshotStatus.DRAINING:
                        return True
                return False
            case RegionalViewSnapshotStatus.DRAINING:
                return next_ == RegionalViewSnapshotStatus.STOPPED
        return False

    def move_to(self, next_: RegionalViewSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional view snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_exposure(self) -> float:
        return round(float(self.quantity) + self.null_ratio, 2)

    def copy(self) -> RegionalViewSnapshot:
        return RegionalViewSnapshot(
            code=self.code,
            label=self.label,
            score=self.score,
            notes=self.notes,
            quantity=self.quantity,
            external_ref=self.external_ref,
            reviewer=self.reviewer,
            version=self.version,
            bytes_scanned=self.bytes_scanned,
            null_ratio=self.null_ratio,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_regional_view_snapshot(code: str, label: str) -> RegionalViewSnapshot:
    """Starts a regional view snapshot in status idle."""
    return RegionalViewSnapshot(
        code=code,
        label=label,
        score=0.0,
        notes="",
        quantity=0,
        external_ref="",
        reviewer="",
        version=0,
        bytes_scanned=0,
        null_ratio=0.0,
        region="",
        status=RegionalViewSnapshotStatus.IDLE,
    )


class RegionalViewSnapshotRule(Protocol):
    """A rule a regional view snapshot must pass. Check returns its problems, or none."""

    def check(self, item: RegionalViewSnapshot) -> list[str]: ...


@dataclass
class RegionalViewSnapshotVersionRangeRule:
    min: int
    max: int

    def check(self, item: RegionalViewSnapshot) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalViewSnapshotExternalRefLengthRule:
    max_length: int

    def check(self, item: RegionalViewSnapshot) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalViewSnapshotRequiredNotesRule:
    message: str

    def check(self, item: RegionalViewSnapshot) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalViewSnapshotValidator:
    """Runs every rule of a regional view snapshot."""

    rules: list[RegionalViewSnapshotRule]

    def validate(self, item: RegionalViewSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalViewSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalViewSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_view_snapshot_validator() -> RegionalViewSnapshotValidator:
    return RegionalViewSnapshotValidator(
        rules=[RegionalViewSnapshotVersionRangeRule(min=64, max=86400), RegionalViewSnapshotExternalRefLengthRule(max_length=1000), RegionalViewSnapshotRequiredNotesRule(message="regional view snapshot needs a value")],
    )


class RegionalViewSnapshotStore(Protocol):
    """Keeps regional view snapshots by code."""

    def find(self, code: str) -> RegionalViewSnapshot | None: ...

    def save(self, item: RegionalViewSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalViewSnapshot]: ...


@dataclass
class MemoryRegionalViewSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalViewSnapshot]
    order: list[str]

    def find(self, code: str) -> RegionalViewSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalViewSnapshot) -> None:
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

    def list(self) -> list[RegionalViewSnapshot]:
        out: list[RegionalViewSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_view_snapshot_store() -> RegionalViewSnapshotStore:
    return MemoryRegionalViewSnapshotStore(items={}, order=[])


@dataclass
class CachedRegionalViewSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalViewSnapshotStore
    entries: dict[str, RegionalViewSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalViewSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalViewSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalViewSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalViewSnapshot]:
        return self.inner.list()


def new_cached_regional_view_snapshot_store(
    inner: MemoryRegionalViewSnapshotStore,
    ttl: int,
    clock: Clock,
) -> RegionalViewSnapshotStore:
    return CachedRegionalViewSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalViewSnapshotQuery:
    """Selects regional view snapshots. Empty fields match all."""

    region: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalViewSnapshot) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalViewSnapshot]) -> list[RegionalViewSnapshot]:
        matched: list[RegionalViewSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_view_snapshots(
    store: RegionalViewSnapshotStore,
    query: RegionalViewSnapshotQuery,
) -> list[RegionalViewSnapshot]:
    return query.apply(store.list())


@dataclass
class RegionalViewSnapshotView:
    """How screens and exports show a regional view snapshot."""

    code: str
    label: str
    score: str
    notes_text: str
    quantity_text: str
    external_ref: str
    reviewer: str
    version: str
    bytes_scanned: str
    null_ratio: str
    region_text: str
    status_label: str


def to_regional_view_snapshot_view(item: RegionalViewSnapshot) -> RegionalViewSnapshotView:
    return RegionalViewSnapshotView(
        code=item.code,
        label=item.label,
        score=format(item.score, ".2f"),
        notes_text=item.notes,
        quantity_text=str(item.quantity),
        external_ref=truncate(item.external_ref, 64),
        reviewer=truncate(item.reviewer, 40),
        version=str(item.version),
        bytes_scanned=str(item.bytes_scanned),
        null_ratio=format(item.null_ratio, ".2f"),
        region_text=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_regional_view_snapshot_views(items: list[RegionalViewSnapshot]) -> list[RegionalViewSnapshotView]:
    views: list[RegionalViewSnapshotView] = []
    for item in items:
        views.append(to_regional_view_snapshot_view(item))
    return views


def sum_regional_view_snapshot_view(view: RegionalViewSnapshotView) -> float:
    parsed_score = float(view.score)
    parsed_quantity = int(view.quantity_text)
    parsed_version = int(view.version)
    return parsed_score + float(parsed_quantity) + float(parsed_version)


@dataclass
class RegionalViewSnapshotManager:
    """Moves regional view snapshots through their life cycle and keeps a journal of what it did."""

    store: RegionalViewSnapshotStore
    validator: RegionalViewSnapshotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional view snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalViewSnapshotStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional view snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalViewSnapshotStatus.STOPPED)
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


def new_regional_view_snapshot_manager(
    store: RegionalViewSnapshotStore,
    clock: Clock,
) -> RegionalViewSnapshotManager:
    return RegionalViewSnapshotManager(
        store=store,
        validator=default_regional_view_snapshot_validator(),
        clock=clock,
        journal=[],
    )


def regional_view_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 84216.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 84216.0:
            break
        spent += amount
        accepted += 1
    return accepted


def regional_view_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def summarize_weighted_cache_entry_milestones_for_snapshot(
    items: list[WeightedCacheEntryMilestone],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_regional_view_snapshots_from_milestone(
    items: list[WeightedCacheEntryMilestone],
) -> list[RegionalViewSnapshot]:
    out: list[RegionalViewSnapshot] = []
    for item in items:
        derived = new_regional_view_snapshot(item.code + "-draft", item.label())
        out.append(derived)
    return out


def apply_regional_view_snapshot(item: RegionalViewSnapshot) -> float:
    return weighted_cache_entry_milestone_weight(9, True)
