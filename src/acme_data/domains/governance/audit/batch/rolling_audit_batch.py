"""Rolling audit batches: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.consent_entry.legacy_consent_entry import LegacyConsentEntry
from acme_data.domains.governance.consent.consent_entry.manual_consent_threshold import (
    manual_consent_threshold_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RollingAuditBatchStatus(StrEnum):
    """Where a rolling audit batch is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RollingAuditBatch:
    """The record of a rolling audit batch and its current status."""

    code: str
    name: str
    owner_team: str
    budget: float
    version: int
    region: str
    revision: int
    schema_version: int
    created_at: int
    sequence: int
    status: RollingAuditBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingAuditBatchStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RollingAuditBatchStatus) -> bool:
        match self.status:
            case RollingAuditBatchStatus.NEW:
                return next_ == RollingAuditBatchStatus.RUNNING or next_ == RollingAuditBatchStatus.DONE
            case RollingAuditBatchStatus.QUEUED:
                return next_ == RollingAuditBatchStatus.DONE
            case RollingAuditBatchStatus.RUNNING:
                match next_:
                    case RollingAuditBatchStatus.DONE:
                        return True
                return False
            case RollingAuditBatchStatus.DONE:
                match next_:
                    case RollingAuditBatchStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingAuditBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling audit batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_exposure(self) -> float:
        return round(float(self.sequence) + float(self.version), 2)

    def copy(self) -> RollingAuditBatch:
        return RollingAuditBatch(
            code=self.code,
            name=self.name,
            owner_team=self.owner_team,
            budget=self.budget,
            version=self.version,
            region=self.region,
            revision=self.revision,
            schema_version=self.schema_version,
            created_at=self.created_at,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_rolling_audit_batch(code: str, name: str) -> RollingAuditBatch:
    """Starts a rolling audit batch in status new."""
    return RollingAuditBatch(
        code=code,
        name=name,
        owner_team="",
        budget=0.0,
        version=0,
        region="",
        revision=0,
        schema_version=0,
        created_at=0,
        sequence=0,
        status=RollingAuditBatchStatus.NEW,
    )


class RollingAuditBatchRule(Protocol):
    """A rule a rolling audit batch must pass. Check returns its problems, or none."""

    def check(self, item: RollingAuditBatch) -> list[str]: ...


@dataclass
class RollingAuditBatchRequiredCodeRule:
    message: str

    def check(self, item: RollingAuditBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingAuditBatchRegionLengthRule:
    max_length: int

    def check(self, item: RollingAuditBatch) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingAuditBatchRequiredOwnerTeamRule:
    message: str

    def check(self, item: RollingAuditBatch) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingAuditBatchAllowedNameRule:
    allowed: list[str]

    def check(self, item: RollingAuditBatch) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is out of range"]
        return []


@dataclass
class RollingAuditBatchSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: RollingAuditBatch) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingAuditBatchRevisionRangeRule:
    min: int
    max: int

    def check(self, item: RollingAuditBatch) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class RollingAuditBatchValidator:
    """Runs every rule of a rolling audit batch."""

    rules: list[RollingAuditBatchRule]

    def validate(self, item: RollingAuditBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingAuditBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingAuditBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_audit_batch_validator() -> RollingAuditBatchValidator:
    return RollingAuditBatchValidator(
        rules=[RollingAuditBatchRequiredCodeRule(message="rolling audit batch needs an entry"), RollingAuditBatchRegionLengthRule(max_length=255), RollingAuditBatchRequiredOwnerTeamRule(message="rolling audit batch needs an entry"), RollingAuditBatchAllowedNameRule(allowed=["default", "pending", "batched"]), RollingAuditBatchSchemaVersionRangeRule(min=255, max=3600), RollingAuditBatchRevisionRangeRule(min=120, max=3600)],
    )


class RollingAuditBatchStore(Protocol):
    """Keeps rolling audit batches by code."""

    def find(self, code: str) -> RollingAuditBatch | None: ...

    def save(self, item: RollingAuditBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingAuditBatch]: ...


@dataclass
class MemoryRollingAuditBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingAuditBatch]
    order: list[str]

    def find(self, code: str) -> RollingAuditBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingAuditBatch) -> None:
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

    def list(self) -> list[RollingAuditBatch]:
        out: list[RollingAuditBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_audit_batch_store() -> RollingAuditBatchStore:
    return MemoryRollingAuditBatchStore(items={}, order=[])


@dataclass
class CachedRollingAuditBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingAuditBatchStore
    entries: dict[str, RollingAuditBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingAuditBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingAuditBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingAuditBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingAuditBatch]:
        return self.inner.list()


def new_cached_rolling_audit_batch_store(
    inner: MemoryRollingAuditBatchStore,
    ttl: int,
    clock: Clock,
) -> RollingAuditBatchStore:
    return CachedRollingAuditBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollingAuditBatchQuery:
    """Selects rolling audit batches. Empty fields match all."""

    owner_team: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingAuditBatch) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingAuditBatch]) -> list[RollingAuditBatch]:
        matched: list[RollingAuditBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_audit_batches(
    store: RollingAuditBatchStore,
    query: RollingAuditBatchQuery,
) -> list[RollingAuditBatch]:
    return query.apply(store.list())


@dataclass
class RollingAuditBatchView:
    """How screens and exports show a rolling audit batch."""

    code: str
    name_text: str
    owner_team: str
    budget_text: str
    version_text: str
    region: str
    revision: str
    schema_version_text: str
    created_at_text: str
    sequence: str
    status_label: str


def to_rolling_audit_batch_view(item: RollingAuditBatch) -> RollingAuditBatchView:
    return RollingAuditBatchView(
        code=truncate(item.code, 80),
        name_text=item.name,
        owner_team=truncate(item.owner_team, 80),
        budget_text=format(item.budget, ".2f"),
        version_text=str(item.version),
        region=item.region,
        revision=str(item.revision),
        schema_version_text=str(item.schema_version),
        created_at_text=str(item.created_at),
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_audit_batch_views(items: list[RollingAuditBatch]) -> list[RollingAuditBatchView]:
    views: list[RollingAuditBatchView] = []
    for item in items:
        views.append(to_rolling_audit_batch_view(item))
    return views


def sum_rolling_audit_batch_view(view: RollingAuditBatchView) -> float:
    parsed_budget = float(view.budget_text)
    parsed_version = int(view.version_text)
    parsed_revision = int(view.revision)
    return parsed_budget + float(parsed_version) + float(parsed_revision)


@dataclass
class RollingAuditBatchManager:
    """Moves rolling audit batches through their life cycle and keeps a journal of what it did."""

    store: RollingAuditBatchStore
    validator: RollingAuditBatchValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling audit batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingAuditBatchStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling audit batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingAuditBatchStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_rolling_audit_batch_manager(store: RollingAuditBatchStore, clock: Clock) -> RollingAuditBatchManager:
    return RollingAuditBatchManager(
        store=store,
        validator=default_rolling_audit_batch_validator(),
        clock=clock,
        journal=[],
    )


def classify_rolling_audit_batch(score: float) -> str:
    """Names the band a rolling audit batch score falls in."""
    if score < 16.6:
        return "minimal"
    if score < 39.7:
        return "watch"
    if score < 46.2:
        return "medium"
    if score < 63.5:
        return "high"
    return "elevated"


def rolling_audit_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 75161.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 75161.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_rolling_audit_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-audit-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_legacy_consent_entries_for_batch(items: list[LegacyConsentEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_rolling_audit_batches_from_entry(items: list[LegacyConsentEntry]) -> list[RollingAuditBatch]:
    out: list[RollingAuditBatch] = []
    for item in items:
        derived = new_rolling_audit_batch(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def merge_rolling_audit_batch(item: RollingAuditBatch) -> str:
    return manual_consent_threshold_bucket(item.adjusted_exposure())
