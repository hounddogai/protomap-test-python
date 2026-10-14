"""Global analysis manifests: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class GlobalAnalysisManifestStatus(StrEnum):
    """Where a global analysis manifest is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GlobalAnalysisManifest:
    """A global analysis manifest. Its code is unique within a tenant."""

    code: str
    name: str
    grace_days: int
    threshold: float
    active: bool
    freshness_hours: int
    pinned: bool
    starts_at: int
    row_count: int
    status: GlobalAnalysisManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalAnalysisManifestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GlobalAnalysisManifestStatus) -> bool:
        match self.status:
            case GlobalAnalysisManifestStatus.DRAFT:
                match next_:
                    case GlobalAnalysisManifestStatus.PENDING:
                        return True
                return False
            case GlobalAnalysisManifestStatus.PENDING:
                return next_ == GlobalAnalysisManifestStatus.SUSPENDED or next_ == GlobalAnalysisManifestStatus.CLOSED
            case GlobalAnalysisManifestStatus.ACTIVE:
                match next_:
                    case GlobalAnalysisManifestStatus.SUSPENDED:
                        return True
                return False
            case GlobalAnalysisManifestStatus.SUSPENDED:
                match next_:
                    case GlobalAnalysisManifestStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalAnalysisManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global analysis manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_total(self) -> float:
        return round(float(self.freshness_hours) + float(self.row_count), 2)

    def copy(self) -> GlobalAnalysisManifest:
        return GlobalAnalysisManifest(
            code=self.code,
            name=self.name,
            grace_days=self.grace_days,
            threshold=self.threshold,
            active=self.active,
            freshness_hours=self.freshness_hours,
            pinned=self.pinned,
            starts_at=self.starts_at,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_global_analysis_manifest(code: str, name: str) -> GlobalAnalysisManifest:
    """Starts a global analysis manifest in status draft."""
    return GlobalAnalysisManifest(
        code=code,
        name=name,
        grace_days=0,
        threshold=0.0,
        active=False,
        freshness_hours=0,
        pinned=False,
        starts_at=0,
        row_count=0,
        status=GlobalAnalysisManifestStatus.DRAFT,
    )


class GlobalAnalysisManifestRule(Protocol):
    """A rule a global analysis manifest must pass. Check returns its problems, or none."""

    def check(self, item: GlobalAnalysisManifest) -> list[str]: ...


@dataclass
class GlobalAnalysisManifestFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: GlobalAnalysisManifest) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalAnalysisManifestNameLengthRule:
    max_length: int

    def check(self, item: GlobalAnalysisManifest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalAnalysisManifestActiveGuardRule:
    limit: int

    def check(self, item: GlobalAnalysisManifest) -> list[str]:
        if item.active and item.grace_days > self.limit:
            return [f"grace days {item.grace_days} exceeds {self.limit} while active"]
        return []


@dataclass
class GlobalAnalysisManifestGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: GlobalAnalysisManifest) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalAnalysisManifestValidator:
    """Runs every rule of a global analysis manifest."""

    rules: list[GlobalAnalysisManifestRule]

    def validate(self, item: GlobalAnalysisManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalAnalysisManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalAnalysisManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_analysis_manifest_validator() -> GlobalAnalysisManifestValidator:
    return GlobalAnalysisManifestValidator(
        rules=[GlobalAnalysisManifestFreshnessHoursRangeRule(min=16, max=255), GlobalAnalysisManifestNameLengthRule(max_length=32), GlobalAnalysisManifestActiveGuardRule(limit=86400), GlobalAnalysisManifestGraceDaysRangeRule(min=32, max=1000)],
    )


class GlobalAnalysisManifestStore(Protocol):
    """Keeps global analysis manifests by code."""

    def find(self, code: str) -> GlobalAnalysisManifest | None: ...

    def save(self, item: GlobalAnalysisManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalAnalysisManifest]: ...


@dataclass
class MemoryGlobalAnalysisManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalAnalysisManifest]
    order: list[str]

    def find(self, code: str) -> GlobalAnalysisManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalAnalysisManifest) -> None:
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

    def list(self) -> list[GlobalAnalysisManifest]:
        out: list[GlobalAnalysisManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_analysis_manifest_store() -> GlobalAnalysisManifestStore:
    return MemoryGlobalAnalysisManifestStore(items={}, order=[])


@dataclass
class CachedGlobalAnalysisManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalAnalysisManifestStore
    entries: dict[str, GlobalAnalysisManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalAnalysisManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalAnalysisManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalAnalysisManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalAnalysisManifest]:
        return self.inner.list()


def new_cached_global_analysis_manifest_store(
    inner: MemoryGlobalAnalysisManifestStore,
    ttl: int,
    clock: Clock,
) -> GlobalAnalysisManifestStore:
    return CachedGlobalAnalysisManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalAnalysisManifestQuery:
    """Selects global analysis manifests. Empty fields match all."""

    name: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalAnalysisManifest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalAnalysisManifest]) -> list[GlobalAnalysisManifest]:
        matched: list[GlobalAnalysisManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_analysis_manifests(
    store: GlobalAnalysisManifestStore,
    query: GlobalAnalysisManifestQuery,
) -> list[GlobalAnalysisManifest]:
    return query.apply(store.list())


@dataclass
class GlobalAnalysisManifestService:
    """Moves global analysis manifests through their life cycle and keeps a journal of what it did."""

    store: GlobalAnalysisManifestStore
    validator: GlobalAnalysisManifestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global analysis manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalAnalysisManifestStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global analysis manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalAnalysisManifestStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_global_analysis_manifest_service(
    store: GlobalAnalysisManifestStore,
    clock: Clock,
) -> GlobalAnalysisManifestService:
    return GlobalAnalysisManifestService(
        store=store,
        validator=default_global_analysis_manifest_validator(),
        clock=clock,
        journal=[],
    )


def global_analysis_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def normalize_global_analysis_manifest_code(code: str) -> str:
    """Puts a global analysis manifest code in its canonical GAM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GAM-"):
        return clean
    return f"GAM-{clean.replace(' ', '-')}"


def global_analysis_manifest_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
