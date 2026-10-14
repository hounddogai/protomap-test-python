"""Notebook targets: the record, its validation rules, stores, workflow, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.bundle.default_notebook_variance import default_notebook_variance_weight
from acme_data.domains.notebooks.notebook.bundle.notebook_forecast import NotebookForecast
from acme_data.domains.notebooks.snapshot.assignment.adaptive_snapshot_forecast import (
    AdaptiveSnapshotForecast,
    adaptive_snapshot_forecast_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class NotebookTargetStatus(StrEnum):
    """Where a notebook target is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class NotebookTarget:
    """A notebook target. Its code is unique within a tenant."""

    code: str
    name: str
    column: str
    label: str
    batch_size: int
    floor_value: float
    external_ref: str
    status: NotebookTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookTargetStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: NotebookTargetStatus) -> bool:
        match self.status:
            case NotebookTargetStatus.IDLE:
                return next_ == NotebookTargetStatus.WARMING or next_ == NotebookTargetStatus.READY
            case NotebookTargetStatus.WARMING:
                return next_ == NotebookTargetStatus.READY or next_ == NotebookTargetStatus.STOPPED
            case NotebookTargetStatus.READY:
                return next_ == NotebookTargetStatus.DRAINING or next_ == NotebookTargetStatus.STOPPED
            case NotebookTargetStatus.DRAINING:
                match next_:
                    case NotebookTargetStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: NotebookTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'notebook target'} {self.code}"

    def net_value(self) -> float:
        return round(self.floor_value * float(self.batch_size), 2)

    def copy(self) -> NotebookTarget:
        return NotebookTarget(
            code=self.code,
            name=self.name,
            column=self.column,
            label=self.label,
            batch_size=self.batch_size,
            floor_value=self.floor_value,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_notebook_target(code: str, name: str) -> NotebookTarget:
    """Starts a notebook target in status idle."""
    return NotebookTarget(
        code=code,
        name=name,
        column="",
        label="",
        batch_size=0,
        floor_value=0.0,
        external_ref="",
        status=NotebookTargetStatus.IDLE,
    )


class NotebookTargetRule(Protocol):
    """A rule a notebook target must pass. Check returns its problems, or none."""

    def check(self, item: NotebookTarget) -> list[str]: ...


@dataclass
class NotebookTargetCodeLengthRule:
    max_length: int

    def check(self, item: NotebookTarget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookTargetAllowedCodeRule:
    allowed: list[str]

    def check(self, item: NotebookTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class NotebookTargetRequiredNameRule:
    message: str

    def check(self, item: NotebookTarget) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookTargetValidator:
    """Runs every rule of a notebook target."""

    rules: list[NotebookTargetRule]

    def validate(self, item: NotebookTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: NotebookTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_target_validator() -> NotebookTargetValidator:
    return NotebookTargetValidator(
        rules=[NotebookTargetCodeLengthRule(max_length=32), NotebookTargetAllowedCodeRule(allowed=["regional"]), NotebookTargetRequiredNameRule(message="notebook target needs this field")],
    )


class NotebookTargetStore(Protocol):
    """Keeps notebook targets by code."""

    def find(self, code: str) -> NotebookTarget | None: ...

    def save(self, item: NotebookTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookTarget]: ...


@dataclass
class MemoryNotebookTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookTarget]
    order: list[str]

    def find(self, code: str) -> NotebookTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookTarget) -> None:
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

    def list(self) -> list[NotebookTarget]:
        out: list[NotebookTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_target_store() -> NotebookTargetStore:
    return MemoryNotebookTargetStore(items={}, order=[])


@dataclass
class CachedNotebookTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookTargetStore
    entries: dict[str, NotebookTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookTarget]:
        return self.inner.list()


def new_cached_notebook_target_store(
    inner: MemoryNotebookTargetStore,
    ttl: int,
    clock: Clock,
) -> NotebookTargetStore:
    return CachedNotebookTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class NotebookTargetQuery:
    """Selects notebook targets. Empty fields match all."""

    name: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookTarget) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookTarget]) -> list[NotebookTarget]:
        matched: list[NotebookTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_targets(store: NotebookTargetStore, query: NotebookTargetQuery) -> list[NotebookTarget]:
    return query.apply(store.list())


@dataclass
class NotebookTargetDesk:
    """Moves notebook targets through their life cycle and keeps a journal of what it did."""

    store: NotebookTargetStore
    validator: NotebookTargetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook target {code} not found")
        self.validator.require_valid(item)
        item.move_to(NotebookTargetStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(NotebookTargetStatus.STOPPED)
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


def new_notebook_target_desk(store: NotebookTargetStore, clock: Clock) -> NotebookTargetDesk:
    return NotebookTargetDesk(store=store, validator=default_notebook_target_validator(), clock=clock, journal=[])


def merge_notebook_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def notebook_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 88511.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 88511.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_notebook_forecasts_for_target(items: list[NotebookForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_notebook_targets_from_forecast(items: list[NotebookForecast]) -> list[NotebookTarget]:
    out: list[NotebookTarget] = []
    for item in items:
        derived = new_notebook_target(item.code + "-copy", item.label())
        out.append(derived)
    return out


def settle_notebook_target(item: NotebookTarget) -> float:
    return default_notebook_variance_weight(7, True)


def summarize_adaptive_snapshot_forecasts_for_target(items: list[AdaptiveSnapshotForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_notebook_targets_from_forecast_extra(items: list[AdaptiveSnapshotForecast]) -> list[NotebookTarget]:
    out: list[NotebookTarget] = []
    for item in items:
        derived = new_notebook_target(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def merge_notebook_target(item: NotebookTarget) -> str:
    return adaptive_snapshot_forecast_bucket(item.net_value())
