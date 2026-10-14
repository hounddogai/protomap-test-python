"""Pending training run manifests: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PendingTrainingRunManifestStatus(StrEnum):
    """Where a pending training run manifest is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingTrainingRunManifest:
    """The record of a pending training run manifest and its current status."""

    code: str
    title: str
    window_days: int
    null_ratio: float
    country: str
    archived: bool
    partition: str
    status: PendingTrainingRunManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingTrainingRunManifestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingTrainingRunManifestStatus) -> bool:
        match self.status:
            case PendingTrainingRunManifestStatus.DRAFT:
                return next_ == PendingTrainingRunManifestStatus.ACTIVE or next_ == PendingTrainingRunManifestStatus.SUSPENDED
            case PendingTrainingRunManifestStatus.PENDING:
                return next_ == PendingTrainingRunManifestStatus.SUSPENDED
            case PendingTrainingRunManifestStatus.ACTIVE:
                return next_ == PendingTrainingRunManifestStatus.SUSPENDED or next_ == PendingTrainingRunManifestStatus.CLOSED
            case PendingTrainingRunManifestStatus.SUSPENDED:
                match next_:
                    case PendingTrainingRunManifestStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingTrainingRunManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending training run manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_load(self) -> float:
        return round(self.null_ratio + float(self.window_days), 2)

    def copy(self) -> PendingTrainingRunManifest:
        return PendingTrainingRunManifest(
            code=self.code,
            title=self.title,
            window_days=self.window_days,
            null_ratio=self.null_ratio,
            country=self.country,
            archived=self.archived,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_pending_training_run_manifest(code: str, title: str) -> PendingTrainingRunManifest:
    """Starts a pending training run manifest in status draft."""
    return PendingTrainingRunManifest(
        code=code,
        title=title,
        window_days=0,
        null_ratio=0.0,
        country="",
        archived=False,
        partition="",
        status=PendingTrainingRunManifestStatus.DRAFT,
    )


class PendingTrainingRunManifestRule(Protocol):
    """A rule a pending training run manifest must pass. Check returns its problems, or none."""

    def check(self, item: PendingTrainingRunManifest) -> list[str]: ...


@dataclass
class PendingTrainingRunManifestNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: PendingTrainingRunManifest) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingTrainingRunManifestRequiredTitleRule:
    message: str

    def check(self, item: PendingTrainingRunManifest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingTrainingRunManifestArchivedGuardRule:
    limit: int

    def check(self, item: PendingTrainingRunManifest) -> list[str]:
        if item.archived and item.window_days > self.limit:
            return [f"window days {item.window_days} exceeds {self.limit} while archived"]
        return []


@dataclass
class PendingTrainingRunManifestValidator:
    """Runs every rule of a pending training run manifest."""

    rules: list[PendingTrainingRunManifestRule]

    def validate(self, item: PendingTrainingRunManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingTrainingRunManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingTrainingRunManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_training_run_manifest_validator() -> PendingTrainingRunManifestValidator:
    return PendingTrainingRunManifestValidator(
        rules=[PendingTrainingRunManifestNullRatioRangeRule(min=9.2, max=796.4), PendingTrainingRunManifestRequiredTitleRule(message="pending training run manifest needs an entry"), PendingTrainingRunManifestArchivedGuardRule(limit=3600)],
    )


class PendingTrainingRunManifestStore(Protocol):
    """Keeps pending training run manifests by code."""

    def find(self, code: str) -> PendingTrainingRunManifest | None: ...

    def save(self, item: PendingTrainingRunManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingTrainingRunManifest]: ...


@dataclass
class MemoryPendingTrainingRunManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingTrainingRunManifest]
    order: list[str]

    def find(self, code: str) -> PendingTrainingRunManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingTrainingRunManifest) -> None:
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

    def list(self) -> list[PendingTrainingRunManifest]:
        out: list[PendingTrainingRunManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_training_run_manifest_store() -> PendingTrainingRunManifestStore:
    return MemoryPendingTrainingRunManifestStore(items={}, order=[])


@dataclass
class CachedPendingTrainingRunManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingTrainingRunManifestStore
    entries: dict[str, PendingTrainingRunManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingTrainingRunManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingTrainingRunManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingTrainingRunManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingTrainingRunManifest]:
        return self.inner.list()


def new_cached_pending_training_run_manifest_store(
    inner: MemoryPendingTrainingRunManifestStore,
    ttl: int,
    clock: Clock,
) -> PendingTrainingRunManifestStore:
    return CachedPendingTrainingRunManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingTrainingRunManifestQuery:
    """Selects pending training run manifests. Empty fields match all."""

    country: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingTrainingRunManifest) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingTrainingRunManifest]) -> list[PendingTrainingRunManifest]:
        matched: list[PendingTrainingRunManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_training_run_manifests(
    store: PendingTrainingRunManifestStore,
    query: PendingTrainingRunManifestQuery,
) -> list[PendingTrainingRunManifest]:
    return query.apply(store.list())


@dataclass
class PendingTrainingRunManifestDesk:
    """Moves pending training run manifests through their life cycle and keeps a journal of what it did."""

    store: PendingTrainingRunManifestStore
    validator: PendingTrainingRunManifestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending training run manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingTrainingRunManifestStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending training run manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingTrainingRunManifestStatus.CLOSED)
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


def new_pending_training_run_manifest_desk(
    store: PendingTrainingRunManifestStore,
    clock: Clock,
) -> PendingTrainingRunManifestDesk:
    return PendingTrainingRunManifestDesk(
        store=store,
        validator=default_pending_training_run_manifest_validator(),
        clock=clock,
        journal=[],
    )


def merge_pending_training_run_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_pending_training_run_manifest(score: float) -> str:
    """Names the band a pending training run manifest score falls in."""
    if score < 61.8:
        return "elevated"
    if score < 90.9:
        return "high"
    return "medium"


def normalize_pending_training_run_manifest_code(code: str) -> str:
    """Puts a pending training run manifest code in its canonical PTRM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PTRM-"):
        return clean
    return f"PTRM-{clean.replace(' ', '-')}"


def probe_pending_training_run_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-training-run-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
