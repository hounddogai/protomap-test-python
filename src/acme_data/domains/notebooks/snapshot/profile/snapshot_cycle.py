"""Snapshot cycles: the record, its validation rules, stores, views, workflow, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.milestone.cell_run_rollup import cell_run_rollup_weight
from acme_data.domains.notebooks.cell_run.milestone.weighted_cell_run_preference import WeightedCellRunPreference
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class SnapshotCycleStatus(StrEnum):
    """Where a snapshot cycle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SnapshotCycle:
    """The record of a snapshot cycle and its current status."""

    code: str
    label: str
    visible: bool
    archived: bool
    sequence: int
    source: str
    column: str
    bytes_scanned: int
    status: SnapshotCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotCycleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SnapshotCycleStatus) -> bool:
        match self.status:
            case SnapshotCycleStatus.CREATED:
                return next_ == SnapshotCycleStatus.PUBLISHED
            case SnapshotCycleStatus.VALIDATED:
                return next_ == SnapshotCycleStatus.PUBLISHED or next_ == SnapshotCycleStatus.RETIRED
            case SnapshotCycleStatus.PUBLISHED:
                match next_:
                    case SnapshotCycleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SnapshotCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'snapshot cycle'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.bytes_scanned) - float(self.sequence), 2)

    def copy(self) -> SnapshotCycle:
        return SnapshotCycle(
            code=self.code,
            label=self.label,
            visible=self.visible,
            archived=self.archived,
            sequence=self.sequence,
            source=self.source,
            column=self.column,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_snapshot_cycle(code: str, label: str) -> SnapshotCycle:
    """Starts a snapshot cycle in status created."""
    return SnapshotCycle(
        code=code,
        label=label,
        visible=False,
        archived=False,
        sequence=0,
        source="",
        column="",
        bytes_scanned=0,
        status=SnapshotCycleStatus.CREATED,
    )


class SnapshotCycleRule(Protocol):
    """A rule a snapshot cycle must pass. Check returns its problems, or none."""

    def check(self, item: SnapshotCycle) -> list[str]: ...


@dataclass
class SnapshotCycleRequiredLabelRule:
    message: str

    def check(self, item: SnapshotCycle) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SnapshotCycleCodeLengthRule:
    max_length: int

    def check(self, item: SnapshotCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotCycleAllowedSourceRule:
    allowed: list[str]

    def check(self, item: SnapshotCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.source) in self.allowed:
            return [f"source {item.source} is duplicated"]
        return []


@dataclass
class SnapshotCycleSequenceRangeRule:
    min: int
    max: int

    def check(self, item: SnapshotCycle) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SnapshotCycleValidator:
    """Runs every rule of a snapshot cycle."""

    rules: list[SnapshotCycleRule]

    def validate(self, item: SnapshotCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SnapshotCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SnapshotCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_snapshot_cycle_validator() -> SnapshotCycleValidator:
    return SnapshotCycleValidator(
        rules=[SnapshotCycleRequiredLabelRule(message="snapshot cycle needs this field"), SnapshotCycleCodeLengthRule(max_length=16), SnapshotCycleAllowedSourceRule(allowed=["legacy"]), SnapshotCycleSequenceRangeRule(min=16, max=3600)],
    )


class SnapshotCycleStore(Protocol):
    """Keeps snapshot cycles by code."""

    def find(self, code: str) -> SnapshotCycle | None: ...

    def save(self, item: SnapshotCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SnapshotCycle]: ...


@dataclass
class MemorySnapshotCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SnapshotCycle]
    order: list[str]

    def find(self, code: str) -> SnapshotCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SnapshotCycle) -> None:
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

    def list(self) -> list[SnapshotCycle]:
        out: list[SnapshotCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_snapshot_cycle_store() -> SnapshotCycleStore:
    return MemorySnapshotCycleStore(items={}, order=[])


@dataclass
class CachedSnapshotCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySnapshotCycleStore
    entries: dict[str, SnapshotCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SnapshotCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SnapshotCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SnapshotCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SnapshotCycle]:
        return self.inner.list()


def new_cached_snapshot_cycle_store(inner: MemorySnapshotCycleStore, ttl: int, clock: Clock) -> SnapshotCycleStore:
    return CachedSnapshotCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SnapshotCycleQuery:
    """Selects snapshot cycles. Empty fields match all."""

    source: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: SnapshotCycle) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SnapshotCycle]) -> list[SnapshotCycle]:
        matched: list[SnapshotCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_snapshot_cycles(store: SnapshotCycleStore, query: SnapshotCycleQuery) -> list[SnapshotCycle]:
    return query.apply(store.list())


@dataclass
class SnapshotCycleView:
    """How screens and exports show a snapshot cycle."""

    code: str
    label_text: str
    visible: str
    archived: str
    sequence: str
    source_text: str
    column: str
    bytes_scanned_text: str
    status_label: str


def to_snapshot_cycle_view(item: SnapshotCycle) -> SnapshotCycleView:
    return SnapshotCycleView(
        code=truncate(item.code, 80),
        label_text=item.label,
        visible=f"{item.visible}",
        archived=f"{item.archived}",
        sequence=str(item.sequence),
        source_text=item.source,
        column=item.column,
        bytes_scanned_text=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_snapshot_cycle_views(items: list[SnapshotCycle]) -> list[SnapshotCycleView]:
    views: list[SnapshotCycleView] = []
    for item in items:
        views.append(to_snapshot_cycle_view(item))
    return views


def sum_snapshot_cycle_view(view: SnapshotCycleView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    return float(parsed_sequence) + float(parsed_bytes_scanned)


@dataclass
class SnapshotCycleManager:
    """Moves snapshot cycles through their life cycle and keeps a journal of what it did."""

    store: SnapshotCycleStore
    validator: SnapshotCycleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(SnapshotCycleStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SnapshotCycleStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_snapshot_cycle_manager(store: SnapshotCycleStore, clock: Clock) -> SnapshotCycleManager:
    return SnapshotCycleManager(store=store, validator=default_snapshot_cycle_validator(), clock=clock, journal=[])


def snapshot_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.28
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_snapshot_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("snapshot-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def snapshot_cycle_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_weighted_cell_run_preferences_for_cycle(items: list[WeightedCellRunPreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_snapshot_cycles_from_preference(items: list[WeightedCellRunPreference]) -> list[SnapshotCycle]:
    out: list[SnapshotCycle] = []
    for item in items:
        derived = new_snapshot_cycle(item.code + "-copy", item.label())
        out.append(derived)
    return out


def estimate_snapshot_cycle(item: SnapshotCycle) -> float:
    return cell_run_rollup_weight(4, True)
