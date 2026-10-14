"""Manual steward thresholds: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class ManualStewardThresholdStatus(StrEnum):
    """Where a manual steward threshold is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualStewardThreshold:
    """The record of a manual steward threshold and its current status."""

    code: str
    name: str
    notes: str
    drift: float
    ceiling: float
    timezone: str
    unit: str
    status: ManualStewardThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualStewardThresholdStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualStewardThresholdStatus) -> bool:
        match self.status:
            case ManualStewardThresholdStatus.NEW:
                match next_:
                    case ManualStewardThresholdStatus.RUNNING:
                        return True
                return False
            case ManualStewardThresholdStatus.QUEUED:
                match next_:
                    case ManualStewardThresholdStatus.RUNNING:
                        return True
                return False
            case ManualStewardThresholdStatus.RUNNING:
                match next_:
                    case ManualStewardThresholdStatus.FAILED:
                        return True
                return False
            case ManualStewardThresholdStatus.DONE:
                match next_:
                    case ManualStewardThresholdStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualStewardThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual steward threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_exposure(self) -> float:
        return round(self.ceiling + self.drift, 2)

    def copy(self) -> ManualStewardThreshold:
        return ManualStewardThreshold(
            code=self.code,
            name=self.name,
            notes=self.notes,
            drift=self.drift,
            ceiling=self.ceiling,
            timezone=self.timezone,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_manual_steward_threshold(code: str, name: str) -> ManualStewardThreshold:
    """Starts a manual steward threshold in status new."""
    return ManualStewardThreshold(
        code=code,
        name=name,
        notes="",
        drift=0.0,
        ceiling=0.0,
        timezone="",
        unit="",
        status=ManualStewardThresholdStatus.NEW,
    )


class ManualStewardThresholdRule(Protocol):
    """A rule a manual steward threshold must pass. Check returns its problems, or none."""

    def check(self, item: ManualStewardThreshold) -> list[str]: ...


@dataclass
class ManualStewardThresholdAllowedNotesRule:
    allowed: list[str]

    def check(self, item: ManualStewardThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.notes) in self.allowed:
            return [f"notes {item.notes} is unknown"]
        return []


@dataclass
class ManualStewardThresholdRequiredNotesRule:
    message: str

    def check(self, item: ManualStewardThreshold) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualStewardThresholdRequiredTimezoneRule:
    message: str

    def check(self, item: ManualStewardThreshold) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualStewardThresholdValidator:
    """Runs every rule of a manual steward threshold."""

    rules: list[ManualStewardThresholdRule]

    def validate(self, item: ManualStewardThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualStewardThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualStewardThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_steward_threshold_validator() -> ManualStewardThresholdValidator:
    return ManualStewardThresholdValidator(
        rules=[ManualStewardThresholdAllowedNotesRule(allowed=["legacy"]), ManualStewardThresholdRequiredNotesRule(message="manual steward threshold needs this field"), ManualStewardThresholdRequiredTimezoneRule(message="manual steward threshold needs an entry")],
    )


class ManualStewardThresholdStore(Protocol):
    """Keeps manual steward thresholds by code."""

    def find(self, code: str) -> ManualStewardThreshold | None: ...

    def save(self, item: ManualStewardThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualStewardThreshold]: ...


@dataclass
class MemoryManualStewardThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualStewardThreshold]
    order: list[str]

    def find(self, code: str) -> ManualStewardThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualStewardThreshold) -> None:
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

    def list(self) -> list[ManualStewardThreshold]:
        out: list[ManualStewardThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_steward_threshold_store() -> ManualStewardThresholdStore:
    return MemoryManualStewardThresholdStore(items={}, order=[])


@dataclass
class CachedManualStewardThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualStewardThresholdStore
    entries: dict[str, ManualStewardThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualStewardThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualStewardThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualStewardThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualStewardThreshold]:
        return self.inner.list()


def new_cached_manual_steward_threshold_store(
    inner: MemoryManualStewardThresholdStore,
    ttl: int,
    clock: Clock,
) -> ManualStewardThresholdStore:
    return CachedManualStewardThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualStewardThresholdQuery:
    """Selects manual steward thresholds. Empty fields match all."""

    unit: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualStewardThreshold) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualStewardThreshold]) -> list[ManualStewardThreshold]:
        matched: list[ManualStewardThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_steward_thresholds(
    store: ManualStewardThresholdStore,
    query: ManualStewardThresholdQuery,
) -> list[ManualStewardThreshold]:
    return query.apply(store.list())


@dataclass
class ManualStewardThresholdView:
    """How screens and exports show a manual steward threshold."""

    code: str
    name_text: str
    notes: str
    drift_text: str
    ceiling_text: str
    timezone: str
    unit: str
    status_label: str


def to_manual_steward_threshold_view(item: ManualStewardThreshold) -> ManualStewardThresholdView:
    return ManualStewardThresholdView(
        code=item.code,
        name_text=truncate(item.name, 120),
        notes=item.notes,
        drift_text=format(item.drift, ".2f"),
        ceiling_text=format(item.ceiling, ".2f"),
        timezone=item.timezone,
        unit=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_manual_steward_threshold_views(items: list[ManualStewardThreshold]) -> list[ManualStewardThresholdView]:
    views: list[ManualStewardThresholdView] = []
    for item in items:
        views.append(to_manual_steward_threshold_view(item))
    return views


def sum_manual_steward_threshold_view(view: ManualStewardThresholdView) -> float:
    parsed_drift = float(view.drift_text)
    parsed_ceiling = float(view.ceiling_text)
    return parsed_drift + parsed_ceiling


@dataclass
class ManualStewardThresholdCoordinator:
    """Moves manual steward thresholds through their life cycle and keeps a journal of what it did."""

    store: ManualStewardThresholdStore
    validator: ManualStewardThresholdValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual steward threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualStewardThresholdStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual steward threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualStewardThresholdStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_manual_steward_threshold_coordinator(
    store: ManualStewardThresholdStore,
    clock: Clock,
) -> ManualStewardThresholdCoordinator:
    return ManualStewardThresholdCoordinator(
        store=store,
        validator=default_manual_steward_threshold_validator(),
        clock=clock,
        journal=[],
    )


def manual_steward_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def manual_steward_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.9
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
