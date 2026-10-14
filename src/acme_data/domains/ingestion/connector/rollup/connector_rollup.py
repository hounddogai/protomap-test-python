"""Connector rollups: the record, its validation rules, stores, views, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.exception.mapping_score import MappingScore
from acme_data.domains.ingestion.mapping.exception.scheduled_mapping_manifest import (
    scheduled_mapping_manifest_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ConnectorRollupStatus(StrEnum):
    """Where a connector rollup is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ConnectorRollup:
    """A connector rollup. Its code is unique within a tenant."""

    code: str
    name: str
    retries: int
    label: str
    margin: float
    owner_id: str
    drift: float
    status: ConnectorRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorRollupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ConnectorRollupStatus) -> bool:
        match self.status:
            case ConnectorRollupStatus.DRAFT:
                return next_ == ConnectorRollupStatus.PENDING or next_ == ConnectorRollupStatus.ACTIVE
            case ConnectorRollupStatus.PENDING:
                return next_ == ConnectorRollupStatus.ACTIVE or next_ == ConnectorRollupStatus.CLOSED
            case ConnectorRollupStatus.ACTIVE:
                return next_ == ConnectorRollupStatus.SUSPENDED or next_ == ConnectorRollupStatus.CLOSED
            case ConnectorRollupStatus.SUSPENDED:
                match next_:
                    case ConnectorRollupStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ConnectorRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'connector rollup'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.retries) + self.margin, 2)

    def copy(self) -> ConnectorRollup:
        return ConnectorRollup(
            code=self.code,
            name=self.name,
            retries=self.retries,
            label=self.label,
            margin=self.margin,
            owner_id=self.owner_id,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_connector_rollup(code: str, name: str) -> ConnectorRollup:
    """Starts a connector rollup in status draft."""
    return ConnectorRollup(
        code=code,
        name=name,
        retries=0,
        label="",
        margin=0.0,
        owner_id="",
        drift=0.0,
        status=ConnectorRollupStatus.DRAFT,
    )


class ConnectorRollupRule(Protocol):
    """A rule a connector rollup must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorRollup) -> list[str]: ...


@dataclass
class ConnectorRollupRetriesRangeRule:
    min: int
    max: int

    def check(self, item: ConnectorRollup) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class ConnectorRollupOwnerIdLengthRule:
    max_length: int

    def check(self, item: ConnectorRollup) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorRollupLabelLengthRule:
    max_length: int

    def check(self, item: ConnectorRollup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorRollupValidator:
    """Runs every rule of a connector rollup."""

    rules: list[ConnectorRollupRule]

    def validate(self, item: ConnectorRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConnectorRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_rollup_validator() -> ConnectorRollupValidator:
    return ConnectorRollupValidator(
        rules=[ConnectorRollupRetriesRangeRule(min=32, max=1000), ConnectorRollupOwnerIdLengthRule(max_length=64), ConnectorRollupLabelLengthRule(max_length=3600)],
    )


class ConnectorRollupStore(Protocol):
    """Keeps connector rollups by code."""

    def find(self, code: str) -> ConnectorRollup | None: ...

    def save(self, item: ConnectorRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConnectorRollup]: ...


@dataclass
class MemoryConnectorRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConnectorRollup]
    order: list[str]

    def find(self, code: str) -> ConnectorRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConnectorRollup) -> None:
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

    def list(self) -> list[ConnectorRollup]:
        out: list[ConnectorRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_connector_rollup_store() -> ConnectorRollupStore:
    return MemoryConnectorRollupStore(items={}, order=[])


@dataclass
class CachedConnectorRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConnectorRollupStore
    entries: dict[str, ConnectorRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConnectorRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConnectorRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConnectorRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConnectorRollup]:
        return self.inner.list()


def new_cached_connector_rollup_store(
    inner: MemoryConnectorRollupStore,
    ttl: int,
    clock: Clock,
) -> ConnectorRollupStore:
    return CachedConnectorRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConnectorRollupQuery:
    """Selects connector rollups. Empty fields match all."""

    name: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConnectorRollup) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConnectorRollup]) -> list[ConnectorRollup]:
        matched: list[ConnectorRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_connector_rollups(store: ConnectorRollupStore, query: ConnectorRollupQuery) -> list[ConnectorRollup]:
    return query.apply(store.list())


@dataclass
class ConnectorRollupView:
    """How screens and exports show a connector rollup."""

    code: str
    name_text: str
    retries_text: str
    label: str
    margin: str
    owner_id: str
    drift: str
    status_label: str


def to_connector_rollup_view(item: ConnectorRollup) -> ConnectorRollupView:
    return ConnectorRollupView(
        code=item.code,
        name_text=item.name,
        retries_text=str(item.retries),
        label=item.label,
        margin=format(item.margin, ".2f"),
        owner_id=truncate(item.owner_id, 64),
        drift=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_connector_rollup_views(items: list[ConnectorRollup]) -> list[ConnectorRollupView]:
    views: list[ConnectorRollupView] = []
    for item in items:
        views.append(to_connector_rollup_view(item))
    return views


def sum_connector_rollup_view(view: ConnectorRollupView) -> float:
    parsed_retries = int(view.retries_text)
    parsed_margin = float(view.margin)
    parsed_drift = float(view.drift)
    return float(parsed_retries) + parsed_margin + parsed_drift


@dataclass
class ConnectorRollupReport:
    """Totals of connector rollups by name."""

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


def build_connector_rollup_report(title: str, items: list[ConnectorRollup], clock: Clock) -> ConnectorRollupReport:
    groups: dict[str, list[ConnectorRollup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ConnectorRollup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return ConnectorRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ConnectorRollupCoordinator:
    """Moves connector rollups through their life cycle and keeps a journal of what it did."""

    store: ConnectorRollupStore
    validator: ConnectorRollupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConnectorRollupStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConnectorRollupStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_connector_rollup_coordinator(store: ConnectorRollupStore, clock: Clock) -> ConnectorRollupCoordinator:
    return ConnectorRollupCoordinator(
        store=store,
        validator=default_connector_rollup_validator(),
        clock=clock,
        journal=[],
    )


def normalize_connector_rollup_code(code: str) -> str:
    """Puts a connector rollup code in its canonical CR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CR-"):
        return clean
    return f"CR-{clean.replace(' ', '-')}"


def connector_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.82
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_connector_rollup(score: float) -> str:
    """Names the band a connector rollup score falls in."""
    if score < 28.3:
        return "critical"
    if score < 42.4:
        return "elevated"
    return "watch"


def summarize_mapping_scores_for_rollup(items: list[MappingScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_connector_rollups_from_score(items: list[MappingScore]) -> list[ConnectorRollup]:
    out: list[ConnectorRollup] = []
    for item in items:
        derived = new_connector_rollup(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def settle_connector_rollup(item: ConnectorRollup) -> str:
    return scheduled_mapping_manifest_bucket(item.net_load())
