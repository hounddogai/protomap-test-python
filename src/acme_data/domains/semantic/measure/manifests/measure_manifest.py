"""Measure manifests: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class MeasureManifestStatus(StrEnum):
    """Where a measure manifest is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class MeasureManifest:
    """A measure manifest as the measure team keeps it."""

    code: str
    title: str
    starts_at: int
    category: str
    drift: float
    grace_days: int
    discount: float
    status: MeasureManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureManifestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: MeasureManifestStatus) -> bool:
        match self.status:
            case MeasureManifestStatus.DRAFT:
                match next_:
                    case MeasureManifestStatus.PENDING | MeasureManifestStatus.SUSPENDED:
                        return True
                return False
            case MeasureManifestStatus.PENDING:
                return next_ == MeasureManifestStatus.ACTIVE
            case MeasureManifestStatus.ACTIVE:
                return next_ == MeasureManifestStatus.SUSPENDED or next_ == MeasureManifestStatus.CLOSED
            case MeasureManifestStatus.SUSPENDED:
                return next_ == MeasureManifestStatus.CLOSED
        return False

    def move_to(self, next_: MeasureManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_load(self) -> float:
        return round(self.drift * float(self.starts_at), 2)

    def copy(self) -> MeasureManifest:
        return MeasureManifest(
            code=self.code,
            title=self.title,
            starts_at=self.starts_at,
            category=self.category,
            drift=self.drift,
            grace_days=self.grace_days,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_measure_manifest(code: str, title: str) -> MeasureManifest:
    """Starts a measure manifest in status draft."""
    return MeasureManifest(
        code=code,
        title=title,
        starts_at=0,
        category="",
        drift=0.0,
        grace_days=0,
        discount=0.0,
        status=MeasureManifestStatus.DRAFT,
    )


class MeasureManifestRule(Protocol):
    """A rule a measure manifest must pass. Check returns its problems, or none."""

    def check(self, item: MeasureManifest) -> list[str]: ...


@dataclass
class MeasureManifestTitleLengthRule:
    max_length: int

    def check(self, item: MeasureManifest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureManifestRequiredCodeRule:
    message: str

    def check(self, item: MeasureManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureManifestStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: MeasureManifest) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class MeasureManifestRequiredTitleRule:
    message: str

    def check(self, item: MeasureManifest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureManifestValidator:
    """Runs every rule of a measure manifest."""

    rules: list[MeasureManifestRule]

    def validate(self, item: MeasureManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MeasureManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_manifest_validator() -> MeasureManifestValidator:
    return MeasureManifestValidator(
        rules=[MeasureManifestTitleLengthRule(max_length=1000), MeasureManifestRequiredCodeRule(message="measure manifest needs this field"), MeasureManifestStartsAtRangeRule(min=64, max=86400), MeasureManifestRequiredTitleRule(message="measure manifest needs this field")],
    )


class MeasureManifestStore(Protocol):
    """Keeps measure manifests by code."""

    def find(self, code: str) -> MeasureManifest | None: ...

    def save(self, item: MeasureManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MeasureManifest]: ...


@dataclass
class MemoryMeasureManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MeasureManifest]
    order: list[str]

    def find(self, code: str) -> MeasureManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MeasureManifest) -> None:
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

    def list(self) -> list[MeasureManifest]:
        out: list[MeasureManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_measure_manifest_store() -> MeasureManifestStore:
    return MemoryMeasureManifestStore(items={}, order=[])


@dataclass
class CachedMeasureManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMeasureManifestStore
    entries: dict[str, MeasureManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MeasureManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MeasureManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MeasureManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MeasureManifest]:
        return self.inner.list()


def new_cached_measure_manifest_store(
    inner: MemoryMeasureManifestStore,
    ttl: int,
    clock: Clock,
) -> MeasureManifestStore:
    return CachedMeasureManifestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MeasureManifestQuery:
    """Selects measure manifests. Empty fields match all."""

    category: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: MeasureManifest) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MeasureManifest]) -> list[MeasureManifest]:
        matched: list[MeasureManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_measure_manifests(store: MeasureManifestStore, query: MeasureManifestQuery) -> list[MeasureManifest]:
    return query.apply(store.list())


@dataclass
class MeasureManifestView:
    """How screens and exports show a measure manifest."""

    code: str
    title: str
    starts_at_text: str
    category: str
    drift: str
    grace_days: str
    discount_text: str
    status_label: str


def to_measure_manifest_view(item: MeasureManifest) -> MeasureManifestView:
    return MeasureManifestView(
        code=item.code,
        title=truncate(item.title, 120),
        starts_at_text=str(item.starts_at),
        category=item.category,
        drift=format(item.drift, ".2f"),
        grace_days=str(item.grace_days),
        discount_text=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_measure_manifest_views(items: list[MeasureManifest]) -> list[MeasureManifestView]:
    views: list[MeasureManifestView] = []
    for item in items:
        views.append(to_measure_manifest_view(item))
    return views


def sum_measure_manifest_view(view: MeasureManifestView) -> float:
    parsed_starts_at = int(view.starts_at_text)
    parsed_drift = float(view.drift)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_starts_at) + parsed_drift + float(parsed_grace_days)


@dataclass
class MeasureManifestService:
    """Moves measure manifests through their life cycle and keeps a journal of what it did."""

    store: MeasureManifestStore
    validator: MeasureManifestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(MeasureManifestStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MeasureManifestStatus.CLOSED)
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


def new_measure_manifest_service(store: MeasureManifestStore, clock: Clock) -> MeasureManifestService:
    return MeasureManifestService(
        store=store,
        validator=default_measure_manifest_validator(),
        clock=clock,
        journal=[],
    )


def classify_measure_manifest(score: float) -> str:
    """Names the band a measure manifest score falls in."""
    if score < 62.5:
        return "elevated"
    if score < 78.5:
        return "high"
    return "medium"


def measure_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 89358.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 89358.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_measure_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def measure_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
