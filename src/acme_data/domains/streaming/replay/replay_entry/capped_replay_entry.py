"""Capped replay entries: the record, its validation rules, stores, workflow, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.estimate.pending_partition_plan_item import (
    pending_partition_plan_item_weight,
)
from acme_data.domains.streaming.partition_plan.estimate.strict_partition_plan_digest import (
    StrictPartitionPlanDigest,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class CappedReplayEntryStatus(StrEnum):
    """Where a capped replay entry is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CappedReplayEntry:
    """The record of a capped replay entry and its current status."""

    code: str
    label: str
    contact_email: str
    locale: str
    country: str
    currency: str
    starts_at: int
    ceiling: float
    status: CappedReplayEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedReplayEntryStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CappedReplayEntryStatus) -> bool:
        match self.status:
            case CappedReplayEntryStatus.NEW:
                match next_:
                    case CappedReplayEntryStatus.DONE:
                        return True
                return False
            case CappedReplayEntryStatus.QUEUED:
                match next_:
                    case CappedReplayEntryStatus.RUNNING:
                        return True
                return False
            case CappedReplayEntryStatus.RUNNING:
                return next_ == CappedReplayEntryStatus.DONE or next_ == CappedReplayEntryStatus.FAILED
            case CappedReplayEntryStatus.DONE:
                return next_ == CappedReplayEntryStatus.FAILED
        return False

    def move_to(self, next_: CappedReplayEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped replay entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'capped replay entry'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.starts_at) + self.ceiling, 2)

    def copy(self) -> CappedReplayEntry:
        return CappedReplayEntry(
            code=self.code,
            label=self.label,
            contact_email=self.contact_email,
            locale=self.locale,
            country=self.country,
            currency=self.currency,
            starts_at=self.starts_at,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_capped_replay_entry(code: str, label: str) -> CappedReplayEntry:
    """Starts a capped replay entry in status new."""
    return CappedReplayEntry(
        code=code,
        label=label,
        contact_email="",
        locale="",
        country="",
        currency="",
        starts_at=0,
        ceiling=0.0,
        status=CappedReplayEntryStatus.NEW,
    )


class CappedReplayEntryRule(Protocol):
    """A rule a capped replay entry must pass. Check returns its problems, or none."""

    def check(self, item: CappedReplayEntry) -> list[str]: ...


@dataclass
class CappedReplayEntryCeilingRangeRule:
    min: float
    max: float

    def check(self, item: CappedReplayEntry) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class CappedReplayEntryRequiredLocaleRule:
    message: str

    def check(self, item: CappedReplayEntry) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedReplayEntryRequiredLabelRule:
    message: str

    def check(self, item: CappedReplayEntry) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedReplayEntryRequiredCodeRule:
    message: str

    def check(self, item: CappedReplayEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedReplayEntryCodePrefixRule:
    prefix: str

    def check(self, item: CappedReplayEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedReplayEntryStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: CappedReplayEntry) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class CappedReplayEntryValidator:
    """Runs every rule of a capped replay entry."""

    rules: list[CappedReplayEntryRule]

    def validate(self, item: CappedReplayEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedReplayEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedReplayEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_replay_entry_validator() -> CappedReplayEntryValidator:
    return CappedReplayEntryValidator(
        rules=[CappedReplayEntryCeilingRangeRule(min=6.6, max=1665.6), CappedReplayEntryRequiredLocaleRule(message="capped replay entry needs this field"), CappedReplayEntryRequiredLabelRule(message="capped replay entry needs a value"), CappedReplayEntryRequiredCodeRule(message="capped replay entry needs a value"), CappedReplayEntryCodePrefixRule(prefix="OPS"), CappedReplayEntryStartsAtRangeRule(min=16, max=255)],
    )


class CappedReplayEntryStore(Protocol):
    """Keeps capped replay entries by code."""

    def find(self, code: str) -> CappedReplayEntry | None: ...

    def save(self, item: CappedReplayEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedReplayEntry]: ...


@dataclass
class MemoryCappedReplayEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedReplayEntry]
    order: list[str]

    def find(self, code: str) -> CappedReplayEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedReplayEntry) -> None:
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

    def list(self) -> list[CappedReplayEntry]:
        out: list[CappedReplayEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_replay_entry_store() -> CappedReplayEntryStore:
    return MemoryCappedReplayEntryStore(items={}, order=[])


@dataclass
class CachedCappedReplayEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedReplayEntryStore
    entries: dict[str, CappedReplayEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedReplayEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedReplayEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedReplayEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedReplayEntry]:
        return self.inner.list()


def new_cached_capped_replay_entry_store(
    inner: MemoryCappedReplayEntryStore,
    ttl: int,
    clock: Clock,
) -> CappedReplayEntryStore:
    return CachedCappedReplayEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CappedReplayEntryQuery:
    """Selects capped replay entries. Empty fields match all."""

    locale: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedReplayEntry) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedReplayEntry]) -> list[CappedReplayEntry]:
        matched: list[CappedReplayEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_replay_entries(
    store: CappedReplayEntryStore,
    query: CappedReplayEntryQuery,
) -> list[CappedReplayEntry]:
    return query.apply(store.list())


@dataclass
class CappedReplayEntryDesk:
    """Moves capped replay entries through their life cycle and keeps a journal of what it did."""

    store: CappedReplayEntryStore
    validator: CappedReplayEntryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped replay entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedReplayEntryStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped replay entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedReplayEntryStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_capped_replay_entry_desk(store: CappedReplayEntryStore, clock: Clock) -> CappedReplayEntryDesk:
    return CappedReplayEntryDesk(
        store=store,
        validator=default_capped_replay_entry_validator(),
        clock=clock,
        journal=[],
    )


def capped_replay_entry_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def capped_replay_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 79394.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 79394.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_strict_partition_plan_digests_for_entry(items: list[StrictPartitionPlanDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_capped_replay_entries_from_digest(items: list[StrictPartitionPlanDigest]) -> list[CappedReplayEntry]:
    out: list[CappedReplayEntry] = []
    for item in items:
        derived = new_capped_replay_entry(item.code + "-next", item.label())
        out.append(derived)
    return out


def normalize_capped_replay_entry(item: CappedReplayEntry) -> float:
    return pending_partition_plan_item_weight(1, True)
