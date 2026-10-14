"""Connector checkpoints: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.assignment.cursor_digest import classify_cursor_digest
from acme_data.domains.ingestion.cursor.assignment.cursor_window import CursorWindow
from acme_data.domains.ingestion.mapping.item.mapping_estimate import MappingEstimate, mapping_estimate_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ConnectorCheckpointStatus(StrEnum):
    """Where a connector checkpoint is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ConnectorCheckpoint:
    """The record of a connector checkpoint and its current status."""

    code: str
    name: str
    discount: float
    floor_value: float
    version: int
    window_days: int
    pinned: bool
    attributes: dict[str, str]
    status: ConnectorCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorCheckpointStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ConnectorCheckpointStatus) -> bool:
        match self.status:
            case ConnectorCheckpointStatus.REQUESTED:
                match next_:
                    case ConnectorCheckpointStatus.EXPIRED:
                        return True
                return False
            case ConnectorCheckpointStatus.GRANTED:
                return next_ == ConnectorCheckpointStatus.EXPIRED
            case ConnectorCheckpointStatus.REVOKED:
                return next_ == ConnectorCheckpointStatus.EXPIRED
        return False

    def move_to(self, next_: ConnectorCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'connector checkpoint'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_exposure(self) -> float:
        return round(self.floor_value - float(self.version), 2)

    def copy(self) -> ConnectorCheckpoint:
        return ConnectorCheckpoint(
            code=self.code,
            name=self.name,
            discount=self.discount,
            floor_value=self.floor_value,
            version=self.version,
            window_days=self.window_days,
            pinned=self.pinned,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_connector_checkpoint(code: str, name: str) -> ConnectorCheckpoint:
    """Starts a connector checkpoint in status requested."""
    return ConnectorCheckpoint(
        code=code,
        name=name,
        discount=0.0,
        floor_value=0.0,
        version=0,
        window_days=0,
        pinned=False,
        attributes={},
        status=ConnectorCheckpointStatus.REQUESTED,
    )


class ConnectorCheckpointRule(Protocol):
    """A rule a connector checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorCheckpoint) -> list[str]: ...


@dataclass
class ConnectorCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: ConnectorCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorCheckpointRequiredCodeRule:
    message: str

    def check(self, item: ConnectorCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorCheckpointAllowedNameRule:
    allowed: list[str]

    def check(self, item: ConnectorCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is duplicated"]
        return []


@dataclass
class ConnectorCheckpointRequiredNameRule:
    message: str

    def check(self, item: ConnectorCheckpoint) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorCheckpointValidator:
    """Runs every rule of a connector checkpoint."""

    rules: list[ConnectorCheckpointRule]

    def validate(self, item: ConnectorCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConnectorCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_checkpoint_validator() -> ConnectorCheckpointValidator:
    return ConnectorCheckpointValidator(
        rules=[ConnectorCheckpointCodeLengthRule(max_length=86400), ConnectorCheckpointRequiredCodeRule(message="connector checkpoint needs this field"), ConnectorCheckpointAllowedNameRule(allowed=[]), ConnectorCheckpointRequiredNameRule(message="connector checkpoint needs a value")],
    )


class ConnectorCheckpointStore(Protocol):
    """Keeps connector checkpoints by code."""

    def find(self, code: str) -> ConnectorCheckpoint | None: ...

    def save(self, item: ConnectorCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConnectorCheckpoint]: ...


@dataclass
class MemoryConnectorCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConnectorCheckpoint]
    order: list[str]

    def find(self, code: str) -> ConnectorCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConnectorCheckpoint) -> None:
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

    def list(self) -> list[ConnectorCheckpoint]:
        out: list[ConnectorCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_connector_checkpoint_store() -> ConnectorCheckpointStore:
    return MemoryConnectorCheckpointStore(items={}, order=[])


@dataclass
class CachedConnectorCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConnectorCheckpointStore
    entries: dict[str, ConnectorCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConnectorCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConnectorCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConnectorCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConnectorCheckpoint]:
        return self.inner.list()


def new_cached_connector_checkpoint_store(
    inner: MemoryConnectorCheckpointStore,
    ttl: int,
    clock: Clock,
) -> ConnectorCheckpointStore:
    return CachedConnectorCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ConnectorCheckpointQuery:
    """Selects connector checkpoints. Empty fields match all."""

    name: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConnectorCheckpoint) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConnectorCheckpoint]) -> list[ConnectorCheckpoint]:
        matched: list[ConnectorCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_connector_checkpoints(
    store: ConnectorCheckpointStore,
    query: ConnectorCheckpointQuery,
) -> list[ConnectorCheckpoint]:
    return query.apply(store.list())


class ConnectorCheckpointStep(Protocol):
    """One step of the connector checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConnectorCheckpoint, value: float) -> float: ...


@dataclass
class ConnectorCheckpointVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: ConnectorCheckpoint, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class MinimumConnectorCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConnectorCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapConnectorCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConnectorCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentConnectorCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConnectorCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ConnectorCheckpointEngine:
    """Runs the connector checkpoint steps in order and keeps a trace of each."""

    steps: list[ConnectorCheckpointStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ConnectorCheckpoint) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[ConnectorCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_connector_checkpoint_engine() -> ConnectorCheckpointEngine:
    return ConnectorCheckpointEngine(
        steps=[ConnectorCheckpointVersionOffsetAdjuster(weight=0.46), MinimumConnectorCheckpointAdjuster(minimum=42.1), CapConnectorCheckpointAdjuster(cap=7501.0), PercentConnectorCheckpointAdjuster(percent=-17.6)],
        trace=[],
        floor=4.3,
        ceiling=56874.8,
    )


@dataclass
class ConnectorCheckpointView:
    """How screens and exports show a connector checkpoint."""

    code: str
    name: str
    discount: str
    floor_value_text: str
    version: str
    window_days_text: str
    pinned: str
    status_label: str


def to_connector_checkpoint_view(item: ConnectorCheckpoint) -> ConnectorCheckpointView:
    return ConnectorCheckpointView(
        code=truncate(item.code, 40),
        name=truncate(item.name, 64),
        discount=format(item.discount, ".2f"),
        floor_value_text=format(item.floor_value, ".2f"),
        version=str(item.version),
        window_days_text=str(item.window_days),
        pinned=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_connector_checkpoint_views(items: list[ConnectorCheckpoint]) -> list[ConnectorCheckpointView]:
    views: list[ConnectorCheckpointView] = []
    for item in items:
        views.append(to_connector_checkpoint_view(item))
    return views


def sum_connector_checkpoint_view(view: ConnectorCheckpointView) -> float:
    parsed_discount = float(view.discount)
    parsed_floor_value = float(view.floor_value_text)
    parsed_version = int(view.version)
    return parsed_discount + parsed_floor_value + float(parsed_version)


@dataclass
class ConnectorCheckpointReport:
    """Totals of connector checkpoints by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_connector_checkpoint_report(
    title: str,
    items: list[ConnectorCheckpoint],
    clock: Clock,
) -> ConnectorCheckpointReport:
    groups: dict[str, list[ConnectorCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ConnectorCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return ConnectorCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ConnectorCheckpointManager:
    """Moves connector checkpoints through their life cycle and keeps a journal of what it did."""

    store: ConnectorCheckpointStore
    validator: ConnectorCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: ConnectorCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConnectorCheckpointStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConnectorCheckpointStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector checkpoint {code} not found")
        result = self.engine.evaluate(item)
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


def new_connector_checkpoint_manager(store: ConnectorCheckpointStore, clock: Clock) -> ConnectorCheckpointManager:
    return ConnectorCheckpointManager(
        store=store,
        validator=default_connector_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_connector_checkpoint_engine(),
    )


def normalize_connector_checkpoint_code(code: str) -> str:
    """Puts a connector checkpoint code in its canonical CC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CC-"):
        return clean
    return f"CC-{clean.replace(' ', '-')}"


def classify_connector_checkpoint(score: float) -> str:
    """Names the band a connector checkpoint score falls in."""
    if score < 62.7:
        return "medium"
    if score < 78.5:
        return "low"
    if score < 99.2:
        return "elevated"
    return "ok"


def summarize_mapping_estimates_for_checkpoint(items: list[MappingEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_connector_checkpoints_from_estimate(items: list[MappingEstimate]) -> list[ConnectorCheckpoint]:
    out: list[ConnectorCheckpoint] = []
    for item in items:
        derived = new_connector_checkpoint(item.code + "-plan", item.label())
        out.append(derived)
    return out


def reconcile_connector_checkpoint(item: ConnectorCheckpoint) -> str:
    return mapping_estimate_bucket(item.weighted_exposure())


def summarize_cursor_windows_for_checkpoint(items: list[CursorWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_connector_checkpoints_from_window(items: list[CursorWindow]) -> list[ConnectorCheckpoint]:
    out: list[ConnectorCheckpoint] = []
    for item in items:
        derived = new_connector_checkpoint(item.code + "-plan", item.label())
        out.append(derived)
    return out


def settle_connector_checkpoint(item: ConnectorCheckpoint) -> str:
    return classify_cursor_digest(item.weighted_exposure())
