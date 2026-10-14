"""Manual partition plan overrides: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualPartitionPlanOverrideStatus(StrEnum):
    """Where a manual partition plan override is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualPartitionPlanOverride:
    """A manual partition plan override as the partition plan team keeps it."""

    code: str
    label: str
    accuracy: float
    pinned: bool
    created_at: int
    rate: float
    approved: bool
    notes: str
    floor_value: float
    status: ManualPartitionPlanOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualPartitionPlanOverrideStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualPartitionPlanOverrideStatus) -> bool:
        match self.status:
            case ManualPartitionPlanOverrideStatus.NEW:
                return next_ == ManualPartitionPlanOverrideStatus.QUEUED
            case ManualPartitionPlanOverrideStatus.QUEUED:
                match next_:
                    case ManualPartitionPlanOverrideStatus.RUNNING | ManualPartitionPlanOverrideStatus.DONE:
                        return True
                return False
            case ManualPartitionPlanOverrideStatus.RUNNING:
                match next_:
                    case ManualPartitionPlanOverrideStatus.DONE:
                        return True
                return False
            case ManualPartitionPlanOverrideStatus.DONE:
                return next_ == ManualPartitionPlanOverrideStatus.FAILED
        return False

    def move_to(self, next_: ManualPartitionPlanOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual partition plan override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_volume(self) -> float:
        return round(self.rate * self.accuracy, 2)

    def copy(self) -> ManualPartitionPlanOverride:
        return ManualPartitionPlanOverride(
            code=self.code,
            label=self.label,
            accuracy=self.accuracy,
            pinned=self.pinned,
            created_at=self.created_at,
            rate=self.rate,
            approved=self.approved,
            notes=self.notes,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_partition_plan_override(code: str, label: str) -> ManualPartitionPlanOverride:
    """Starts a manual partition plan override in status new."""
    return ManualPartitionPlanOverride(
        code=code,
        label=label,
        accuracy=0.0,
        pinned=False,
        created_at=0,
        rate=0.0,
        approved=False,
        notes="",
        floor_value=0.0,
        status=ManualPartitionPlanOverrideStatus.NEW,
    )


class ManualPartitionPlanOverrideRule(Protocol):
    """A rule a manual partition plan override must pass. Check returns its problems, or none."""

    def check(self, item: ManualPartitionPlanOverride) -> list[str]: ...


@dataclass
class ManualPartitionPlanOverrideAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ManualPartitionPlanOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is unknown"]
        return []


@dataclass
class ManualPartitionPlanOverrideRequiredNotesRule:
    message: str

    def check(self, item: ManualPartitionPlanOverride) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualPartitionPlanOverrideCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ManualPartitionPlanOverride) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualPartitionPlanOverrideRequiredLabelRule:
    message: str

    def check(self, item: ManualPartitionPlanOverride) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualPartitionPlanOverrideLabelLengthRule:
    max_length: int

    def check(self, item: ManualPartitionPlanOverride) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualPartitionPlanOverrideValidator:
    """Runs every rule of a manual partition plan override."""

    rules: list[ManualPartitionPlanOverrideRule]

    def validate(self, item: ManualPartitionPlanOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualPartitionPlanOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualPartitionPlanOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_partition_plan_override_validator() -> ManualPartitionPlanOverrideValidator:
    return ManualPartitionPlanOverrideValidator(
        rules=[ManualPartitionPlanOverrideAllowedLabelRule(allowed=["seasonal", "scheduled", "scheduled"]), ManualPartitionPlanOverrideRequiredNotesRule(message="manual partition plan override needs this field"), ManualPartitionPlanOverrideCreatedAtRangeRule(min=80, max=3600), ManualPartitionPlanOverrideRequiredLabelRule(message="manual partition plan override needs a value"), ManualPartitionPlanOverrideLabelLengthRule(max_length=255)],
    )


class ManualPartitionPlanOverrideStore(Protocol):
    """Keeps manual partition plan overrides by code."""

    def find(self, code: str) -> ManualPartitionPlanOverride | None: ...

    def save(self, item: ManualPartitionPlanOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualPartitionPlanOverride]: ...


@dataclass
class MemoryManualPartitionPlanOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualPartitionPlanOverride]
    order: list[str]

    def find(self, code: str) -> ManualPartitionPlanOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualPartitionPlanOverride) -> None:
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

    def list(self) -> list[ManualPartitionPlanOverride]:
        out: list[ManualPartitionPlanOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_partition_plan_override_store() -> ManualPartitionPlanOverrideStore:
    return MemoryManualPartitionPlanOverrideStore(items={}, order=[])


@dataclass
class CachedManualPartitionPlanOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualPartitionPlanOverrideStore
    entries: dict[str, ManualPartitionPlanOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualPartitionPlanOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualPartitionPlanOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualPartitionPlanOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualPartitionPlanOverride]:
        return self.inner.list()


def new_cached_manual_partition_plan_override_store(
    inner: MemoryManualPartitionPlanOverrideStore,
    ttl: int,
    clock: Clock,
) -> ManualPartitionPlanOverrideStore:
    return CachedManualPartitionPlanOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualPartitionPlanOverrideQuery:
    """Selects manual partition plan overrides. Empty fields match all."""

    label: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualPartitionPlanOverride) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualPartitionPlanOverride]) -> list[ManualPartitionPlanOverride]:
        matched: list[ManualPartitionPlanOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_partition_plan_overrides(
    store: ManualPartitionPlanOverrideStore,
    query: ManualPartitionPlanOverrideQuery,
) -> list[ManualPartitionPlanOverride]:
    return query.apply(store.list())


@dataclass
class ManualPartitionPlanOverrideReport:
    """Totals of manual partition plan overrides by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_manual_partition_plan_override_report(
    title: str,
    items: list[ManualPartitionPlanOverride],
    clock: Clock,
) -> ManualPartitionPlanOverrideReport:
    groups: dict[str, list[ManualPartitionPlanOverride]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualPartitionPlanOverride] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return ManualPartitionPlanOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualPartitionPlanOverrideDesk:
    """Moves manual partition plan overrides through their life cycle and keeps a journal of what it did."""

    store: ManualPartitionPlanOverrideStore
    validator: ManualPartitionPlanOverrideValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual partition plan override {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualPartitionPlanOverrideStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual partition plan override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualPartitionPlanOverrideStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_manual_partition_plan_override_desk(
    store: ManualPartitionPlanOverrideStore,
    clock: Clock,
) -> ManualPartitionPlanOverrideDesk:
    return ManualPartitionPlanOverrideDesk(
        store=store,
        validator=default_manual_partition_plan_override_validator(),
        clock=clock,
        journal=[],
    )


def normalize_manual_partition_plan_override_code(code: str) -> str:
    """Puts a manual partition plan override code in its canonical MPPO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MPPO-"):
        return clean
    return f"MPPO-{clean.replace(' ', '-')}"


def manual_partition_plan_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.95
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
