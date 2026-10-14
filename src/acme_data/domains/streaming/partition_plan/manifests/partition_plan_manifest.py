"""Partition plan manifests: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class PartitionPlanManifestStatus(StrEnum):
    """Where a partition plan manifest is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PartitionPlanManifest:
    """One partition plan manifest, with what the planners need to act on it."""

    code: str
    title: str
    ratio: float
    description: str
    row_count: int
    watermark: int
    reviewer: str
    sequence: int
    country: str
    minimum: float
    grace_days: int
    status: PartitionPlanManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanManifestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanManifestStatus) -> bool:
        match self.status:
            case PartitionPlanManifestStatus.DRAFT:
                match next_:
                    case PartitionPlanManifestStatus.ACTIVE | PartitionPlanManifestStatus.CLOSED:
                        return True
                return False
            case PartitionPlanManifestStatus.PENDING:
                return next_ == PartitionPlanManifestStatus.ACTIVE or next_ == PartitionPlanManifestStatus.CLOSED
            case PartitionPlanManifestStatus.ACTIVE:
                match next_:
                    case PartitionPlanManifestStatus.SUSPENDED | PartitionPlanManifestStatus.CLOSED:
                        return True
                return False
            case PartitionPlanManifestStatus.SUSPENDED:
                match next_:
                    case PartitionPlanManifestStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: PartitionPlanManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_exposure(self) -> float:
        return round(float(self.watermark) * float(self.sequence), 2)

    def copy(self) -> PartitionPlanManifest:
        return PartitionPlanManifest(
            code=self.code,
            title=self.title,
            ratio=self.ratio,
            description=self.description,
            row_count=self.row_count,
            watermark=self.watermark,
            reviewer=self.reviewer,
            sequence=self.sequence,
            country=self.country,
            minimum=self.minimum,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_partition_plan_manifest(code: str, title: str) -> PartitionPlanManifest:
    """Starts a partition plan manifest in status draft."""
    return PartitionPlanManifest(
        code=code,
        title=title,
        ratio=0.0,
        description="",
        row_count=0,
        watermark=0,
        reviewer="",
        sequence=0,
        country="",
        minimum=0.0,
        grace_days=0,
        status=PartitionPlanManifestStatus.DRAFT,
    )


class PartitionPlanManifestRule(Protocol):
    """A rule a partition plan manifest must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanManifest) -> list[str]: ...


@dataclass
class PartitionPlanManifestReviewerLengthRule:
    max_length: int

    def check(self, item: PartitionPlanManifest) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanManifestCodeLengthRule:
    max_length: int

    def check(self, item: PartitionPlanManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanManifestCodePrefixRule:
    prefix: str

    def check(self, item: PartitionPlanManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PartitionPlanManifestRowCountRangeRule:
    min: int
    max: int

    def check(self, item: PartitionPlanManifest) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PartitionPlanManifestRequiredTitleRule:
    message: str

    def check(self, item: PartitionPlanManifest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanManifestAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PartitionPlanManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class PartitionPlanManifestValidator:
    """Runs every rule of a partition plan manifest."""

    rules: list[PartitionPlanManifestRule]

    def validate(self, item: PartitionPlanManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PartitionPlanManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_manifest_validator() -> PartitionPlanManifestValidator:
    return PartitionPlanManifestValidator(
        rules=[PartitionPlanManifestReviewerLengthRule(max_length=255), PartitionPlanManifestCodeLengthRule(max_length=120), PartitionPlanManifestCodePrefixRule(prefix="REF"), PartitionPlanManifestRowCountRangeRule(min=64, max=80), PartitionPlanManifestRequiredTitleRule(message="partition plan manifest needs a value"), PartitionPlanManifestAllowedCodeRule(allowed=["capped"])],
    )


class PartitionPlanManifestStore(Protocol):
    """Keeps partition plan manifests by code."""

    def find(self, code: str) -> PartitionPlanManifest | None: ...

    def save(self, item: PartitionPlanManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PartitionPlanManifest]: ...


@dataclass
class MemoryPartitionPlanManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PartitionPlanManifest]
    order: list[str]

    def find(self, code: str) -> PartitionPlanManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PartitionPlanManifest) -> None:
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

    def list(self) -> list[PartitionPlanManifest]:
        out: list[PartitionPlanManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_partition_plan_manifest_store() -> PartitionPlanManifestStore:
    return MemoryPartitionPlanManifestStore(items={}, order=[])


@dataclass
class CachedPartitionPlanManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPartitionPlanManifestStore
    entries: dict[str, PartitionPlanManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PartitionPlanManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PartitionPlanManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PartitionPlanManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PartitionPlanManifest]:
        return self.inner.list()


def new_cached_partition_plan_manifest_store(
    inner: MemoryPartitionPlanManifestStore,
    ttl: int,
    clock: Clock,
) -> PartitionPlanManifestStore:
    return CachedPartitionPlanManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PartitionPlanManifestQuery:
    """Selects partition plan manifests. Empty fields match all."""

    country: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: PartitionPlanManifest) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PartitionPlanManifest]) -> list[PartitionPlanManifest]:
        matched: list[PartitionPlanManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_partition_plan_manifests(
    store: PartitionPlanManifestStore,
    query: PartitionPlanManifestQuery,
) -> list[PartitionPlanManifest]:
    return query.apply(store.list())


@dataclass
class PartitionPlanManifestCoordinator:
    """Moves partition plan manifests through their life cycle and keeps a journal of what it did."""

    store: PartitionPlanManifestStore
    validator: PartitionPlanManifestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(PartitionPlanManifestStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PartitionPlanManifestStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_partition_plan_manifest_coordinator(
    store: PartitionPlanManifestStore,
    clock: Clock,
) -> PartitionPlanManifestCoordinator:
    return PartitionPlanManifestCoordinator(
        store=store,
        validator=default_partition_plan_manifest_validator(),
        clock=clock,
        journal=[],
    )


def partition_plan_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.99
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_partition_plan_manifest_code(code: str) -> str:
    """Puts a partition plan manifest code in its canonical PPM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PPM-"):
        return clean
    return f"PPM-{clean.replace(' ', '-')}"
