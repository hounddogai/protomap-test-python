"""Mapping manifests: the record, its validation rules, stores, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.claim.mapping_claim import MappingClaim
from acme_data.domains.ingestion.mapping.claim.mapping_window import mapping_window_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class MappingManifestStatus(StrEnum):
    """Where a mapping manifest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class MappingManifest:
    """A mapping manifest as the mapping team keeps it."""

    code: str
    label: str
    retries: int
    window_days: int
    notes: str
    visible: bool
    maximum: float
    starts_at: int
    description: str
    name: str
    status: MappingManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingManifestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: MappingManifestStatus) -> bool:
        match self.status:
            case MappingManifestStatus.PLANNED:
                match next_:
                    case MappingManifestStatus.SCHEDULED | MappingManifestStatus.COMPLETED:
                        return True
                return False
            case MappingManifestStatus.SCHEDULED:
                match next_:
                    case MappingManifestStatus.COMPLETED:
                        return True
                return False
            case MappingManifestStatus.IN_PROGRESS:
                match next_:
                    case MappingManifestStatus.COMPLETED | MappingManifestStatus.CANCELLED:
                        return True
                return False
            case MappingManifestStatus.COMPLETED:
                return next_ == MappingManifestStatus.CANCELLED
        return False

    def move_to(self, next_: MappingManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_load(self) -> float:
        return round(self.maximum - float(self.retries), 2)

    def copy(self) -> MappingManifest:
        return MappingManifest(
            code=self.code,
            label=self.label,
            retries=self.retries,
            window_days=self.window_days,
            notes=self.notes,
            visible=self.visible,
            maximum=self.maximum,
            starts_at=self.starts_at,
            description=self.description,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_mapping_manifest(code: str, label: str) -> MappingManifest:
    """Starts a mapping manifest in status planned."""
    return MappingManifest(
        code=code,
        label=label,
        retries=0,
        window_days=0,
        notes="",
        visible=False,
        maximum=0.0,
        starts_at=0,
        description="",
        name="",
        status=MappingManifestStatus.PLANNED,
    )


class MappingManifestRule(Protocol):
    """A rule a mapping manifest must pass. Check returns its problems, or none."""

    def check(self, item: MappingManifest) -> list[str]: ...


@dataclass
class MappingManifestStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: MappingManifest) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class MappingManifestCodeLengthRule:
    max_length: int

    def check(self, item: MappingManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingManifestRetriesRangeRule:
    min: int
    max: int

    def check(self, item: MappingManifest) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class MappingManifestRequiredLabelRule:
    message: str

    def check(self, item: MappingManifest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingManifestValidator:
    """Runs every rule of a mapping manifest."""

    rules: list[MappingManifestRule]

    def validate(self, item: MappingManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MappingManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MappingManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_mapping_manifest_validator() -> MappingManifestValidator:
    return MappingManifestValidator(
        rules=[MappingManifestStartsAtRangeRule(min=64, max=120), MappingManifestCodeLengthRule(max_length=16), MappingManifestRetriesRangeRule(min=32, max=255), MappingManifestRequiredLabelRule(message="mapping manifest needs a value")],
    )


class MappingManifestStore(Protocol):
    """Keeps mapping manifests by code."""

    def find(self, code: str) -> MappingManifest | None: ...

    def save(self, item: MappingManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MappingManifest]: ...


@dataclass
class MemoryMappingManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MappingManifest]
    order: list[str]

    def find(self, code: str) -> MappingManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MappingManifest) -> None:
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

    def list(self) -> list[MappingManifest]:
        out: list[MappingManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_mapping_manifest_store() -> MappingManifestStore:
    return MemoryMappingManifestStore(items={}, order=[])


@dataclass
class CachedMappingManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMappingManifestStore
    entries: dict[str, MappingManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MappingManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MappingManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MappingManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MappingManifest]:
        return self.inner.list()


def new_cached_mapping_manifest_store(
    inner: MemoryMappingManifestStore,
    ttl: int,
    clock: Clock,
) -> MappingManifestStore:
    return CachedMappingManifestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MappingManifestQuery:
    """Selects mapping manifests. Empty fields match all."""

    label: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: MappingManifest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MappingManifest]) -> list[MappingManifest]:
        matched: list[MappingManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_mapping_manifests(store: MappingManifestStore, query: MappingManifestQuery) -> list[MappingManifest]:
    return query.apply(store.list())


def mapping_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 42487.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 42487.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_mapping_manifest(score: float) -> str:
    """Names the band a mapping manifest score falls in."""
    if score < 5.1:
        return "ok"
    if score < 66.9:
        return "elevated"
    return "medium"


def summarize_mapping_claims_for_manifest(items: list[MappingClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_mapping_manifests_from_claim(items: list[MappingClaim]) -> list[MappingManifest]:
    out: list[MappingManifest] = []
    for item in items:
        derived = new_mapping_manifest(item.code + "-plan", item.label())
        out.append(derived)
    return out


def assign_mapping_manifest(item: MappingManifest) -> str:
    return mapping_window_bucket(item.weighted_load())
