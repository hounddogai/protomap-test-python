"""Snapshot items: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.export_mapping.export_batch import ExportBatch
from acme_data.domains.notebooks.export_item.export_mapping.lenient_export_mapping import (
    lenient_export_mapping_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class SnapshotItemStatus(StrEnum):
    """Where a snapshot item is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SnapshotItem:
    """The record of a snapshot item and its current status."""

    code: str
    name: str
    source: str
    row_count: int
    visible: bool
    version: int
    cost: float
    status: SnapshotItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotItemStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SnapshotItemStatus) -> bool:
        match self.status:
            case SnapshotItemStatus.PROPOSED:
                return next_ == SnapshotItemStatus.APPROVED or next_ == SnapshotItemStatus.WITHDRAWN
            case SnapshotItemStatus.APPROVED:
                return next_ == SnapshotItemStatus.REJECTED
            case SnapshotItemStatus.REJECTED:
                return next_ == SnapshotItemStatus.WITHDRAWN
        return False

    def move_to(self, next_: SnapshotItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'snapshot item'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.version) + float(self.row_count), 2)

    def copy(self) -> SnapshotItem:
        return SnapshotItem(
            code=self.code,
            name=self.name,
            source=self.source,
            row_count=self.row_count,
            visible=self.visible,
            version=self.version,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_snapshot_item(code: str, name: str) -> SnapshotItem:
    """Starts a snapshot item in status proposed."""
    return SnapshotItem(
        code=code,
        name=name,
        source="",
        row_count=0,
        visible=False,
        version=0,
        cost=0.0,
        status=SnapshotItemStatus.PROPOSED,
    )


class SnapshotItemRule(Protocol):
    """A rule a snapshot item must pass. Check returns its problems, or none."""

    def check(self, item: SnapshotItem) -> list[str]: ...


@dataclass
class SnapshotItemVisibleGuardRule:
    limit: int

    def check(self, item: SnapshotItem) -> list[str]:
        if item.visible and item.row_count > self.limit:
            return [f"row count {item.row_count} exceeds {self.limit} while visible"]
        return []


@dataclass
class SnapshotItemAllowedNameRule:
    allowed: list[str]

    def check(self, item: SnapshotItem) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is too long"]
        return []


@dataclass
class SnapshotItemVersionRangeRule:
    min: int
    max: int

    def check(self, item: SnapshotItem) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class SnapshotItemRequiredSourceRule:
    message: str

    def check(self, item: SnapshotItem) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class SnapshotItemCodePrefixRule:
    prefix: str

    def check(self, item: SnapshotItem) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SnapshotItemSourceLengthRule:
    max_length: int

    def check(self, item: SnapshotItem) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotItemValidator:
    """Runs every rule of a snapshot item."""

    rules: list[SnapshotItemRule]

    def validate(self, item: SnapshotItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SnapshotItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SnapshotItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_snapshot_item_validator() -> SnapshotItemValidator:
    return SnapshotItemValidator(
        rules=[SnapshotItemVisibleGuardRule(limit=64), SnapshotItemAllowedNameRule(allowed=["manual"]), SnapshotItemVersionRangeRule(min=32, max=120), SnapshotItemRequiredSourceRule(message="snapshot item needs a value"), SnapshotItemCodePrefixRule(prefix="ACM"), SnapshotItemSourceLengthRule(max_length=1000)],
    )


class SnapshotItemStore(Protocol):
    """Keeps snapshot items by code."""

    def find(self, code: str) -> SnapshotItem | None: ...

    def save(self, item: SnapshotItem) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SnapshotItem]: ...


@dataclass
class MemorySnapshotItemStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SnapshotItem]
    order: list[str]

    def find(self, code: str) -> SnapshotItem | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SnapshotItem) -> None:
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

    def list(self) -> list[SnapshotItem]:
        out: list[SnapshotItem] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_snapshot_item_store() -> SnapshotItemStore:
    return MemorySnapshotItemStore(items={}, order=[])


@dataclass
class CachedSnapshotItemStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySnapshotItemStore
    entries: dict[str, SnapshotItem]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SnapshotItem | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SnapshotItem | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SnapshotItem) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SnapshotItem]:
        return self.inner.list()


def new_cached_snapshot_item_store(inner: MemorySnapshotItemStore, ttl: int, clock: Clock) -> SnapshotItemStore:
    return CachedSnapshotItemStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SnapshotItemQuery:
    """Selects snapshot items. Empty fields match all."""

    source: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: SnapshotItem) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SnapshotItem]) -> list[SnapshotItem]:
        matched: list[SnapshotItem] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_snapshot_items(store: SnapshotItemStore, query: SnapshotItemQuery) -> list[SnapshotItem]:
    return query.apply(store.list())


class SnapshotItemAdjuster(Protocol):
    """One step of the snapshot item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SnapshotItem, value: float) -> float: ...


@dataclass
class SnapshotItemRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: SnapshotItem, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class SourceSnapshotItemAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: SnapshotItem, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapSnapshotItemAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SnapshotItem, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedSnapshotItemAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SnapshotItem, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumSnapshotItemAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SnapshotItem, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingSnapshotItemAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SnapshotItem, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SnapshotItemEngine:
    """Runs the snapshot item steps in order and keeps a trace of each."""

    steps: list[SnapshotItemAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SnapshotItem) -> float:
        current = item.projected_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SnapshotItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_snapshot_item_engine(flags: Registry) -> SnapshotItemEngine:
    return SnapshotItemEngine(
        steps=[SnapshotItemRowCountOffsetAdjuster(weight=1.97), SourceSnapshotItemAdjuster(factors={"west": 1.06, "south": 0.85, "north": 0.9}), CapSnapshotItemAdjuster(cap=2858.0), FlaggedSnapshotItemAdjuster(flags=flags, flag="snapshot-item-strict", percent=7.7), MinimumSnapshotItemAdjuster(minimum=10.3), RoundingSnapshotItemAdjuster(step=5.0)],
        trace=[],
        floor=3.7,
        ceiling=18023.9,
    )


@dataclass
class SnapshotItemView:
    """How screens and exports show a snapshot item."""

    code: str
    name: str
    source_text: str
    row_count_text: str
    visible: str
    version_text: str
    cost: str
    status_label: str


def to_snapshot_item_view(item: SnapshotItem) -> SnapshotItemView:
    return SnapshotItemView(
        code=truncate(item.code, 120),
        name=truncate(item.name, 80),
        source_text=item.source,
        row_count_text=str(item.row_count),
        visible=f"{item.visible}",
        version_text=str(item.version),
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_snapshot_item_views(items: list[SnapshotItem]) -> list[SnapshotItemView]:
    views: list[SnapshotItemView] = []
    for item in items:
        views.append(to_snapshot_item_view(item))
    return views


def sum_snapshot_item_view(view: SnapshotItemView) -> float:
    parsed_row_count = int(view.row_count_text)
    parsed_version = int(view.version_text)
    parsed_cost = float(view.cost)
    return float(parsed_row_count) + float(parsed_version) + parsed_cost


@dataclass
class SnapshotItemCoordinator:
    """Moves snapshot items through their life cycle and keeps a journal of what it did."""

    store: SnapshotItemStore
    validator: SnapshotItemValidator
    clock: Clock
    journal: list[str]
    engine: SnapshotItemEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot item {code} not found")
        self.validator.require_valid(item)
        item.move_to(SnapshotItemStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot item {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SnapshotItemStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot item {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_snapshot_item_coordinator(
    store: SnapshotItemStore,
    clock: Clock,
    flags: Registry,
) -> SnapshotItemCoordinator:
    return SnapshotItemCoordinator(
        store=store,
        validator=default_snapshot_item_validator(),
        clock=clock,
        journal=[],
        engine=default_snapshot_item_engine(flags),
    )


def normalize_snapshot_item_code(code: str) -> str:
    """Puts a snapshot item code in its canonical SI- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SI-"):
        return clean
    return f"SI-{clean.replace(' ', '-')}"


def classify_snapshot_item(score: float) -> str:
    """Names the band a snapshot item score falls in."""
    if score < 22.8:
        return "minimal"
    if score < 70.7:
        return "watch"
    if score < 78.2:
        return "low"
    return "high"


def summarize_export_batches_for_item(items: list[ExportBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_snapshot_items_from_batch(items: list[ExportBatch]) -> list[SnapshotItem]:
    out: list[SnapshotItem] = []
    for item in items:
        derived = new_snapshot_item(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def merge_snapshot_item(item: SnapshotItem) -> str:
    return lenient_export_mapping_bucket(item.projected_value())
