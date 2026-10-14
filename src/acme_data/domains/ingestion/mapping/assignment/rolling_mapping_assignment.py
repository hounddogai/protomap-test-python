"""Rolling mapping assignments: the record, its validation rules, stores, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.sync_run.audit.default_sync_run_audit import default_sync_run_audit_bucket
from acme_data.domains.ingestion.sync_run.audit.rolling_sync_run_ledger import RollingSyncRunLedger
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class RollingMappingAssignmentStatus(StrEnum):
    """Where a rolling mapping assignment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RollingMappingAssignment:
    """A rolling mapping assignment as the mapping team keeps it."""

    code: str
    name: str
    null_ratio: float
    expires_at: int
    revision: int
    status: RollingMappingAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingMappingAssignmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RollingMappingAssignmentStatus) -> bool:
        match self.status:
            case RollingMappingAssignmentStatus.NEW:
                match next_:
                    case RollingMappingAssignmentStatus.QUEUED:
                        return True
                return False
            case RollingMappingAssignmentStatus.QUEUED:
                match next_:
                    case RollingMappingAssignmentStatus.RUNNING:
                        return True
                return False
            case RollingMappingAssignmentStatus.RUNNING:
                return next_ == RollingMappingAssignmentStatus.DONE or next_ == RollingMappingAssignmentStatus.FAILED
            case RollingMappingAssignmentStatus.DONE:
                match next_:
                    case RollingMappingAssignmentStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingMappingAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling mapping assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_total(self) -> float:
        return round(float(self.revision) - float(self.expires_at), 2)

    def copy(self) -> RollingMappingAssignment:
        return RollingMappingAssignment(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            expires_at=self.expires_at,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rolling_mapping_assignment(code: str, name: str) -> RollingMappingAssignment:
    """Starts a rolling mapping assignment in status new."""
    return RollingMappingAssignment(
        code=code,
        name=name,
        null_ratio=0.0,
        expires_at=0,
        revision=0,
        status=RollingMappingAssignmentStatus.NEW,
    )


class RollingMappingAssignmentRule(Protocol):
    """A rule a rolling mapping assignment must pass. Check returns its problems, or none."""

    def check(self, item: RollingMappingAssignment) -> list[str]: ...


@dataclass
class RollingMappingAssignmentRequiredNameRule:
    message: str

    def check(self, item: RollingMappingAssignment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingMappingAssignmentCodePrefixRule:
    prefix: str

    def check(self, item: RollingMappingAssignment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingMappingAssignmentNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: RollingMappingAssignment) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingMappingAssignmentRevisionRangeRule:
    min: int
    max: int

    def check(self, item: RollingMappingAssignment) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingMappingAssignmentValidator:
    """Runs every rule of a rolling mapping assignment."""

    rules: list[RollingMappingAssignmentRule]

    def validate(self, item: RollingMappingAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingMappingAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingMappingAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_mapping_assignment_validator() -> RollingMappingAssignmentValidator:
    return RollingMappingAssignmentValidator(
        rules=[RollingMappingAssignmentRequiredNameRule(message="rolling mapping assignment needs an entry"), RollingMappingAssignmentCodePrefixRule(prefix="OPS"), RollingMappingAssignmentNullRatioRangeRule(min=4.5, max=3832.2), RollingMappingAssignmentRevisionRangeRule(min=64, max=1000)],
    )


class RollingMappingAssignmentStore(Protocol):
    """Keeps rolling mapping assignments by code."""

    def find(self, code: str) -> RollingMappingAssignment | None: ...

    def save(self, item: RollingMappingAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingMappingAssignment]: ...


@dataclass
class MemoryRollingMappingAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingMappingAssignment]
    order: list[str]

    def find(self, code: str) -> RollingMappingAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingMappingAssignment) -> None:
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

    def list(self) -> list[RollingMappingAssignment]:
        out: list[RollingMappingAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_mapping_assignment_store() -> RollingMappingAssignmentStore:
    return MemoryRollingMappingAssignmentStore(items={}, order=[])


@dataclass
class CachedRollingMappingAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingMappingAssignmentStore
    entries: dict[str, RollingMappingAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingMappingAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingMappingAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingMappingAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingMappingAssignment]:
        return self.inner.list()


def new_cached_rolling_mapping_assignment_store(
    inner: MemoryRollingMappingAssignmentStore,
    ttl: int,
    clock: Clock,
) -> RollingMappingAssignmentStore:
    return CachedRollingMappingAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingMappingAssignmentQuery:
    """Selects rolling mapping assignments. Empty fields match all."""

    name: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingMappingAssignment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingMappingAssignment]) -> list[RollingMappingAssignment]:
        matched: list[RollingMappingAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_mapping_assignments(
    store: RollingMappingAssignmentStore,
    query: RollingMappingAssignmentQuery,
) -> list[RollingMappingAssignment]:
    return query.apply(store.list())


@dataclass
class RollingMappingAssignmentView:
    """How screens and exports show a rolling mapping assignment."""

    code: str
    name_text: str
    null_ratio: str
    expires_at_text: str
    revision: str
    status_label: str


def to_rolling_mapping_assignment_view(item: RollingMappingAssignment) -> RollingMappingAssignmentView:
    return RollingMappingAssignmentView(
        code=truncate(item.code, 80),
        name_text=truncate(item.name, 80),
        null_ratio=format(item.null_ratio, ".2f"),
        expires_at_text=str(item.expires_at),
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_mapping_assignment_views(
    items: list[RollingMappingAssignment],
) -> list[RollingMappingAssignmentView]:
    views: list[RollingMappingAssignmentView] = []
    for item in items:
        views.append(to_rolling_mapping_assignment_view(item))
    return views


def sum_rolling_mapping_assignment_view(view: RollingMappingAssignmentView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_expires_at = int(view.expires_at_text)
    parsed_revision = int(view.revision)
    return parsed_null_ratio + float(parsed_expires_at) + float(parsed_revision)


def merge_rolling_mapping_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rolling_mapping_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.61
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def rolling_mapping_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def summarize_rolling_sync_run_ledgers_for_assignment(items: list[RollingSyncRunLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_rolling_mapping_assignments_from_ledger(
    items: list[RollingSyncRunLedger],
) -> list[RollingMappingAssignment]:
    out: list[RollingMappingAssignment] = []
    for item in items:
        derived = new_rolling_mapping_assignment(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def merge_rolling_mapping_assignment(item: RollingMappingAssignment) -> str:
    return default_sync_run_audit_bucket(item.net_total())
