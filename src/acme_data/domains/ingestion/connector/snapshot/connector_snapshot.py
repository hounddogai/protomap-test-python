"""Connector snapshots: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class ConnectorSnapshotStatus(StrEnum):
    """Where a connector snapshot is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ConnectorSnapshot:
    """A connector snapshot. Its code is unique within a tenant."""

    code: str
    label: str
    tags: list[str]
    source: str
    pinned: bool
    visible: bool
    duration_minutes: int
    notes: str
    weight: float
    feature_name: str
    status: ConnectorSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorSnapshotStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ConnectorSnapshotStatus) -> bool:
        match self.status:
            case ConnectorSnapshotStatus.PLANNED:
                match next_:
                    case ConnectorSnapshotStatus.COMPLETED | ConnectorSnapshotStatus.CANCELLED:
                        return True
                return False
            case ConnectorSnapshotStatus.SCHEDULED:
                return next_ == ConnectorSnapshotStatus.COMPLETED or next_ == ConnectorSnapshotStatus.CANCELLED
            case ConnectorSnapshotStatus.IN_PROGRESS:
                match next_:
                    case ConnectorSnapshotStatus.CANCELLED:
                        return True
                return False
            case ConnectorSnapshotStatus.COMPLETED:
                return next_ == ConnectorSnapshotStatus.CANCELLED
        return False

    def move_to(self, next_: ConnectorSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_value(self) -> float:
        return round(float(self.duration_minutes) * self.weight, 2)

    def copy(self) -> ConnectorSnapshot:
        return ConnectorSnapshot(
            code=self.code,
            label=self.label,
            tags=self.tags,
            source=self.source,
            pinned=self.pinned,
            visible=self.visible,
            duration_minutes=self.duration_minutes,
            notes=self.notes,
            weight=self.weight,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_connector_snapshot(code: str, label: str) -> ConnectorSnapshot:
    """Starts a connector snapshot in status planned."""
    return ConnectorSnapshot(
        code=code,
        label=label,
        tags=[],
        source="",
        pinned=False,
        visible=False,
        duration_minutes=0,
        notes="",
        weight=0.0,
        feature_name="",
        status=ConnectorSnapshotStatus.PLANNED,
    )


class ConnectorSnapshotRule(Protocol):
    """A rule a connector snapshot must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorSnapshot) -> list[str]: ...


@dataclass
class ConnectorSnapshotWeightRangeRule:
    min: float
    max: float

    def check(self, item: ConnectorSnapshot) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConnectorSnapshotRequiredNotesRule:
    message: str

    def check(self, item: ConnectorSnapshot) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorSnapshotRequiredLabelRule:
    message: str

    def check(self, item: ConnectorSnapshot) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorSnapshotAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ConnectorSnapshot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is above maximum"]
        return []


@dataclass
class ConnectorSnapshotValidator:
    """Runs every rule of a connector snapshot."""

    rules: list[ConnectorSnapshotRule]

    def validate(self, item: ConnectorSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConnectorSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_snapshot_validator() -> ConnectorSnapshotValidator:
    return ConnectorSnapshotValidator(
        rules=[ConnectorSnapshotWeightRangeRule(min=5.6, max=4412.9), ConnectorSnapshotRequiredNotesRule(message="connector snapshot needs a value"), ConnectorSnapshotRequiredLabelRule(message="connector snapshot needs a value"), ConnectorSnapshotAllowedLabelRule(allowed=["default"])],
    )


class ConnectorSnapshotStore(Protocol):
    """Keeps connector snapshots by code."""

    def find(self, code: str) -> ConnectorSnapshot | None: ...

    def save(self, item: ConnectorSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConnectorSnapshot]: ...


@dataclass
class MemoryConnectorSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConnectorSnapshot]
    order: list[str]

    def find(self, code: str) -> ConnectorSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConnectorSnapshot) -> None:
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

    def list(self) -> list[ConnectorSnapshot]:
        out: list[ConnectorSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_connector_snapshot_store() -> ConnectorSnapshotStore:
    return MemoryConnectorSnapshotStore(items={}, order=[])


@dataclass
class CachedConnectorSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConnectorSnapshotStore
    entries: dict[str, ConnectorSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConnectorSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConnectorSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConnectorSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConnectorSnapshot]:
        return self.inner.list()


def new_cached_connector_snapshot_store(
    inner: MemoryConnectorSnapshotStore,
    ttl: int,
    clock: Clock,
) -> ConnectorSnapshotStore:
    return CachedConnectorSnapshotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConnectorSnapshotQuery:
    """Selects connector snapshots. Empty fields match all."""

    source: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConnectorSnapshot) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConnectorSnapshot]) -> list[ConnectorSnapshot]:
        matched: list[ConnectorSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_connector_snapshots(
    store: ConnectorSnapshotStore,
    query: ConnectorSnapshotQuery,
) -> list[ConnectorSnapshot]:
    return query.apply(store.list())


class ConnectorSnapshotAdjuster(Protocol):
    """One step of the connector snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConnectorSnapshot, value: float) -> float: ...


@dataclass
class MinimumConnectorSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConnectorSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedConnectorSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConnectorSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingConnectorSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConnectorSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ConnectorSnapshotWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: ConnectorSnapshot, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class PercentConnectorSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConnectorSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ConnectorSnapshotEngine:
    """Runs the connector snapshot steps in order and keeps a trace of each."""

    steps: list[ConnectorSnapshotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ConnectorSnapshot) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[ConnectorSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_connector_snapshot_engine(flags: Registry) -> ConnectorSnapshotEngine:
    return ConnectorSnapshotEngine(
        steps=[MinimumConnectorSnapshotAdjuster(minimum=34.5), FlaggedConnectorSnapshotAdjuster(flags=flags, flag="connector-snapshot-strict", percent=3.1), RoundingConnectorSnapshotAdjuster(step=1.0), ConnectorSnapshotWeightOffsetAdjuster(weight=0.28), PercentConnectorSnapshotAdjuster(percent=13.4)],
        trace=[],
        floor=4.3,
        ceiling=67211.6,
    )


@dataclass
class ConnectorSnapshotView:
    """How screens and exports show a connector snapshot."""

    code_text: str
    label: str
    source: str
    pinned_text: str
    visible: str
    duration_minutes: str
    notes: str
    weight: str
    feature_name: str
    status_label: str


def to_connector_snapshot_view(item: ConnectorSnapshot) -> ConnectorSnapshotView:
    return ConnectorSnapshotView(
        code_text=item.code,
        label=item.label,
        source=item.source,
        pinned_text=f"{item.pinned}",
        visible=f"{item.visible}",
        duration_minutes=str(item.duration_minutes),
        notes=truncate(item.notes, 120),
        weight=format(item.weight, ".2f"),
        feature_name=truncate(item.feature_name, 40),
        status_label=f"{item.status}".upper(),
    )


def to_connector_snapshot_views(items: list[ConnectorSnapshot]) -> list[ConnectorSnapshotView]:
    views: list[ConnectorSnapshotView] = []
    for item in items:
        views.append(to_connector_snapshot_view(item))
    return views


def sum_connector_snapshot_view(view: ConnectorSnapshotView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_weight = float(view.weight)
    return float(parsed_duration_minutes) + parsed_weight


@dataclass
class ConnectorSnapshotDesk:
    """Moves connector snapshots through their life cycle and keeps a journal of what it did."""

    store: ConnectorSnapshotStore
    validator: ConnectorSnapshotValidator
    clock: Clock
    journal: list[str]
    engine: ConnectorSnapshotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConnectorSnapshotStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConnectorSnapshotStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector snapshot {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_connector_snapshot_desk(
    store: ConnectorSnapshotStore,
    clock: Clock,
    flags: Registry,
) -> ConnectorSnapshotDesk:
    return ConnectorSnapshotDesk(
        store=store,
        validator=default_connector_snapshot_validator(),
        clock=clock,
        journal=[],
        engine=default_connector_snapshot_engine(flags),
    )


def normalize_connector_snapshot_code(code: str) -> str:
    """Puts a connector snapshot code in its canonical CS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CS-"):
        return clean
    return f"CS-{clean.replace(' ', '-')}"


def connector_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.33
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_connector_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def connector_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 12347.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 12347.0:
            break
        spent += amount
        accepted += 1
    return accepted
