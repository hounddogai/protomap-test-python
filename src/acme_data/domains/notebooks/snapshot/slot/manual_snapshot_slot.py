"""Manual snapshot slots: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.milestone.fallback_parameter_summary import (
    fallback_parameter_summary_bucket,
)
from acme_data.domains.notebooks.parameter.milestone.parameter_milestone import ParameterMilestone
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualSnapshotSlotStatus(StrEnum):
    """Where a manual snapshot slot is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ManualSnapshotSlot:
    """The record of a manual snapshot slot and its current status."""

    code: str
    title: str
    unit: str
    checksum: str
    reviewer: str
    schema_version: int
    status: ManualSnapshotSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualSnapshotSlotStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ManualSnapshotSlotStatus) -> bool:
        match self.status:
            case ManualSnapshotSlotStatus.IDLE:
                return next_ == ManualSnapshotSlotStatus.READY or next_ == ManualSnapshotSlotStatus.STOPPED
            case ManualSnapshotSlotStatus.WARMING:
                return next_ == ManualSnapshotSlotStatus.STOPPED
            case ManualSnapshotSlotStatus.READY:
                match next_:
                    case ManualSnapshotSlotStatus.DRAINING:
                        return True
                return False
            case ManualSnapshotSlotStatus.DRAINING:
                return next_ == ManualSnapshotSlotStatus.STOPPED
        return False

    def move_to(self, next_: ManualSnapshotSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual snapshot slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return float(self.schema_version)

    def copy(self) -> ManualSnapshotSlot:
        return ManualSnapshotSlot(
            code=self.code,
            title=self.title,
            unit=self.unit,
            checksum=self.checksum,
            reviewer=self.reviewer,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_manual_snapshot_slot(code: str, title: str) -> ManualSnapshotSlot:
    """Starts a manual snapshot slot in status idle."""
    return ManualSnapshotSlot(
        code=code,
        title=title,
        unit="",
        checksum="",
        reviewer="",
        schema_version=0,
        status=ManualSnapshotSlotStatus.IDLE,
    )


class ManualSnapshotSlotRule(Protocol):
    """A rule a manual snapshot slot must pass. Check returns its problems, or none."""

    def check(self, item: ManualSnapshotSlot) -> list[str]: ...


@dataclass
class ManualSnapshotSlotSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: ManualSnapshotSlot) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualSnapshotSlotRequiredChecksumRule:
    message: str

    def check(self, item: ManualSnapshotSlot) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualSnapshotSlotCodePrefixRule:
    prefix: str

    def check(self, item: ManualSnapshotSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualSnapshotSlotRequiredCodeRule:
    message: str

    def check(self, item: ManualSnapshotSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualSnapshotSlotTitleLengthRule:
    max_length: int

    def check(self, item: ManualSnapshotSlot) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualSnapshotSlotAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: ManualSnapshotSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is inconsistent"]
        return []


@dataclass
class ManualSnapshotSlotValidator:
    """Runs every rule of a manual snapshot slot."""

    rules: list[ManualSnapshotSlotRule]

    def validate(self, item: ManualSnapshotSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualSnapshotSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualSnapshotSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_snapshot_slot_validator() -> ManualSnapshotSlotValidator:
    return ManualSnapshotSlotValidator(
        rules=[ManualSnapshotSlotSchemaVersionRangeRule(min=32, max=1000), ManualSnapshotSlotRequiredChecksumRule(message="manual snapshot slot needs a value"), ManualSnapshotSlotCodePrefixRule(prefix="REF"), ManualSnapshotSlotRequiredCodeRule(message="manual snapshot slot needs this field"), ManualSnapshotSlotTitleLengthRule(max_length=16), ManualSnapshotSlotAllowedChecksumRule(allowed=["adaptive", "pending", "batched"])],
    )


class ManualSnapshotSlotStore(Protocol):
    """Keeps manual snapshot slots by code."""

    def find(self, code: str) -> ManualSnapshotSlot | None: ...

    def save(self, item: ManualSnapshotSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualSnapshotSlot]: ...


@dataclass
class MemoryManualSnapshotSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualSnapshotSlot]
    order: list[str]

    def find(self, code: str) -> ManualSnapshotSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualSnapshotSlot) -> None:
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

    def list(self) -> list[ManualSnapshotSlot]:
        out: list[ManualSnapshotSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_snapshot_slot_store() -> ManualSnapshotSlotStore:
    return MemoryManualSnapshotSlotStore(items={}, order=[])


@dataclass
class CachedManualSnapshotSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualSnapshotSlotStore
    entries: dict[str, ManualSnapshotSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualSnapshotSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualSnapshotSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualSnapshotSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualSnapshotSlot]:
        return self.inner.list()


def new_cached_manual_snapshot_slot_store(
    inner: MemoryManualSnapshotSlotStore,
    ttl: int,
    clock: Clock,
) -> ManualSnapshotSlotStore:
    return CachedManualSnapshotSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualSnapshotSlotQuery:
    """Selects manual snapshot slots. Empty fields match all."""

    unit: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualSnapshotSlot) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualSnapshotSlot]) -> list[ManualSnapshotSlot]:
        matched: list[ManualSnapshotSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_snapshot_slots(
    store: ManualSnapshotSlotStore,
    query: ManualSnapshotSlotQuery,
) -> list[ManualSnapshotSlot]:
    return query.apply(store.list())


@dataclass
class ManualSnapshotSlotView:
    """How screens and exports show a manual snapshot slot."""

    code: str
    title: str
    unit: str
    checksum: str
    reviewer: str
    schema_version_text: str
    status_label: str


def to_manual_snapshot_slot_view(item: ManualSnapshotSlot) -> ManualSnapshotSlotView:
    return ManualSnapshotSlotView(
        code=item.code,
        title=truncate(item.title, 80),
        unit=item.unit,
        checksum=truncate(item.checksum, 40),
        reviewer=item.reviewer,
        schema_version_text=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_manual_snapshot_slot_views(items: list[ManualSnapshotSlot]) -> list[ManualSnapshotSlotView]:
    views: list[ManualSnapshotSlotView] = []
    for item in items:
        views.append(to_manual_snapshot_slot_view(item))
    return views


def sum_manual_snapshot_slot_view(view: ManualSnapshotSlotView) -> float:
    parsed_schema_version = int(view.schema_version_text)
    return float(parsed_schema_version)


@dataclass
class ManualSnapshotSlotReport:
    """Totals of manual snapshot slots by unit."""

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


def build_manual_snapshot_slot_report(
    title: str,
    items: list[ManualSnapshotSlot],
    clock: Clock,
) -> ManualSnapshotSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ManualSnapshotSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualSnapshotSlotCoordinator:
    """Moves manual snapshot slots through their life cycle and keeps a journal of what it did."""

    store: ManualSnapshotSlotStore
    validator: ManualSnapshotSlotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual snapshot slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualSnapshotSlotStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual snapshot slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualSnapshotSlotStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_manual_snapshot_slot_coordinator(
    store: ManualSnapshotSlotStore,
    clock: Clock,
) -> ManualSnapshotSlotCoordinator:
    return ManualSnapshotSlotCoordinator(
        store=store,
        validator=default_manual_snapshot_slot_validator(),
        clock=clock,
        journal=[],
    )


def manual_snapshot_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.59
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def manual_snapshot_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def merge_manual_snapshot_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_manual_snapshot_slot(score: float) -> str:
    """Names the band a manual snapshot slot score falls in."""
    if score < 22.3:
        return "minimal"
    if score < 28.0:
        return "low"
    if score < 96.7:
        return "critical"
    return "high"


def summarize_parameter_milestones_for_slot(items: list[ParameterMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_manual_snapshot_slots_from_milestone(items: list[ParameterMilestone]) -> list[ManualSnapshotSlot]:
    out: list[ManualSnapshotSlot] = []
    for item in items:
        derived = new_manual_snapshot_slot(item.code + "-plan", item.label())
        out.append(derived)
    return out


def summarize_manual_snapshot_slot(item: ManualSnapshotSlot) -> str:
    return fallback_parameter_summary_bucket(item.measured_value())
