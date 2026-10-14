"""Regional sync run overrides: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class RegionalSyncRunOverrideStatus(StrEnum):
    """Where a regional sync run override is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RegionalSyncRunOverride:
    """A regional sync run override as the sync run team keeps it."""

    code: str
    name: str
    notes: str
    budget: float
    minimum: float
    retries: int
    owner_team: str
    ratio: float
    feature_name: str
    region: str
    expires_at: int
    status: RegionalSyncRunOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalSyncRunOverrideStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RegionalSyncRunOverrideStatus) -> bool:
        match self.status:
            case RegionalSyncRunOverrideStatus.PLANNED:
                return next_ == RegionalSyncRunOverrideStatus.COMPLETED
            case RegionalSyncRunOverrideStatus.SCHEDULED:
                match next_:
                    case RegionalSyncRunOverrideStatus.IN_PROGRESS | RegionalSyncRunOverrideStatus.COMPLETED:
                        return True
                return False
            case RegionalSyncRunOverrideStatus.IN_PROGRESS:
                match next_:
                    case RegionalSyncRunOverrideStatus.CANCELLED:
                        return True
                return False
            case RegionalSyncRunOverrideStatus.COMPLETED:
                return next_ == RegionalSyncRunOverrideStatus.CANCELLED
        return False

    def move_to(self, next_: RegionalSyncRunOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional sync run override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_value(self) -> float:
        return round(float(self.retries) * self.minimum, 2)

    def copy(self) -> RegionalSyncRunOverride:
        return RegionalSyncRunOverride(
            code=self.code,
            name=self.name,
            notes=self.notes,
            budget=self.budget,
            minimum=self.minimum,
            retries=self.retries,
            owner_team=self.owner_team,
            ratio=self.ratio,
            feature_name=self.feature_name,
            region=self.region,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_regional_sync_run_override(code: str, name: str) -> RegionalSyncRunOverride:
    """Starts a regional sync run override in status planned."""
    return RegionalSyncRunOverride(
        code=code,
        name=name,
        notes="",
        budget=0.0,
        minimum=0.0,
        retries=0,
        owner_team="",
        ratio=0.0,
        feature_name="",
        region="",
        expires_at=0,
        status=RegionalSyncRunOverrideStatus.PLANNED,
    )


class RegionalSyncRunOverrideRule(Protocol):
    """A rule a regional sync run override must pass. Check returns its problems, or none."""

    def check(self, item: RegionalSyncRunOverride) -> list[str]: ...


@dataclass
class RegionalSyncRunOverrideOwnerTeamLengthRule:
    max_length: int

    def check(self, item: RegionalSyncRunOverride) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalSyncRunOverrideNotesLengthRule:
    max_length: int

    def check(self, item: RegionalSyncRunOverride) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalSyncRunOverrideRequiredCodeRule:
    message: str

    def check(self, item: RegionalSyncRunOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalSyncRunOverrideRatioRangeRule:
    min: float
    max: float

    def check(self, item: RegionalSyncRunOverride) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class RegionalSyncRunOverrideRetriesRangeRule:
    min: int
    max: int

    def check(self, item: RegionalSyncRunOverride) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalSyncRunOverrideRequiredOwnerTeamRule:
    message: str

    def check(self, item: RegionalSyncRunOverride) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalSyncRunOverrideValidator:
    """Runs every rule of a regional sync run override."""

    rules: list[RegionalSyncRunOverrideRule]

    def validate(self, item: RegionalSyncRunOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalSyncRunOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalSyncRunOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_sync_run_override_validator() -> RegionalSyncRunOverrideValidator:
    return RegionalSyncRunOverrideValidator(
        rules=[RegionalSyncRunOverrideOwnerTeamLengthRule(max_length=32), RegionalSyncRunOverrideNotesLengthRule(max_length=16), RegionalSyncRunOverrideRequiredCodeRule(message="regional sync run override needs this field"), RegionalSyncRunOverrideRatioRangeRule(min=8.3, max=4833.0), RegionalSyncRunOverrideRetriesRangeRule(min=1000, max=1000), RegionalSyncRunOverrideRequiredOwnerTeamRule(message="regional sync run override needs an entry")],
    )


class RegionalSyncRunOverrideStore(Protocol):
    """Keeps regional sync run overrides by code."""

    def find(self, code: str) -> RegionalSyncRunOverride | None: ...

    def save(self, item: RegionalSyncRunOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalSyncRunOverride]: ...


@dataclass
class MemoryRegionalSyncRunOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalSyncRunOverride]
    order: list[str]

    def find(self, code: str) -> RegionalSyncRunOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalSyncRunOverride) -> None:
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

    def list(self) -> list[RegionalSyncRunOverride]:
        out: list[RegionalSyncRunOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_sync_run_override_store() -> RegionalSyncRunOverrideStore:
    return MemoryRegionalSyncRunOverrideStore(items={}, order=[])


@dataclass
class CachedRegionalSyncRunOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalSyncRunOverrideStore
    entries: dict[str, RegionalSyncRunOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalSyncRunOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalSyncRunOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalSyncRunOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalSyncRunOverride]:
        return self.inner.list()


def new_cached_regional_sync_run_override_store(
    inner: MemoryRegionalSyncRunOverrideStore,
    ttl: int,
    clock: Clock,
) -> RegionalSyncRunOverrideStore:
    return CachedRegionalSyncRunOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalSyncRunOverrideQuery:
    """Selects regional sync run overrides. Empty fields match all."""

    owner_team: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalSyncRunOverride) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalSyncRunOverride]) -> list[RegionalSyncRunOverride]:
        matched: list[RegionalSyncRunOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_sync_run_overrides(
    store: RegionalSyncRunOverrideStore,
    query: RegionalSyncRunOverrideQuery,
) -> list[RegionalSyncRunOverride]:
    return query.apply(store.list())


@dataclass
class RegionalSyncRunOverrideWorkflow:
    """Moves regional sync run overrides through their life cycle and keeps a journal of what it did."""

    store: RegionalSyncRunOverrideStore
    validator: RegionalSyncRunOverrideValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional sync run override {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalSyncRunOverrideStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional sync run override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalSyncRunOverrideStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_regional_sync_run_override_workflow(
    store: RegionalSyncRunOverrideStore,
    clock: Clock,
) -> RegionalSyncRunOverrideWorkflow:
    return RegionalSyncRunOverrideWorkflow(
        store=store,
        validator=default_regional_sync_run_override_validator(),
        clock=clock,
        journal=[],
    )


def normalize_regional_sync_run_override_code(code: str) -> str:
    """Puts a regional sync run override code in its canonical RSRO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSRO-"):
        return clean
    return f"RSRO-{clean.replace(' ', '-')}"


def merge_regional_sync_run_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
