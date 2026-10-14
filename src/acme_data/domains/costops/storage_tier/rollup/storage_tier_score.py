"""Storage tier scores: the record, its validation rules, stores, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.batch.budget_group import BudgetGroup
from acme_data.domains.costops.budget.batch.legacy_budget_entry import legacy_budget_entry_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class StorageTierScoreStatus(StrEnum):
    """Where a storage tier score is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StorageTierScore:
    """A storage tier score as the storage tier team keeps it."""

    code: str
    title: str
    score: float
    region: str
    starts_at: int
    status: StorageTierScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierScoreStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StorageTierScoreStatus) -> bool:
        match self.status:
            case StorageTierScoreStatus.OPEN:
                match next_:
                    case StorageTierScoreStatus.REOPENED | StorageTierScoreStatus.ARCHIVED:
                        return True
                return False
            case StorageTierScoreStatus.IN_REVIEW:
                match next_:
                    case StorageTierScoreStatus.ARCHIVED:
                        return True
                return False
            case StorageTierScoreStatus.RESOLVED:
                return next_ == StorageTierScoreStatus.REOPENED or next_ == StorageTierScoreStatus.ARCHIVED
            case StorageTierScoreStatus.REOPENED:
                match next_:
                    case StorageTierScoreStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: StorageTierScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_total(self) -> float:
        return round(self.score * float(self.starts_at), 2)

    def copy(self) -> StorageTierScore:
        return StorageTierScore(
            code=self.code,
            title=self.title,
            score=self.score,
            region=self.region,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_storage_tier_score(code: str, title: str) -> StorageTierScore:
    """Starts a storage tier score in status open."""
    return StorageTierScore(
        code=code,
        title=title,
        score=0.0,
        region="",
        starts_at=0,
        status=StorageTierScoreStatus.OPEN,
    )


class StorageTierScoreRule(Protocol):
    """A rule a storage tier score must pass. Check returns its problems, or none."""

    def check(self, item: StorageTierScore) -> list[str]: ...


@dataclass
class StorageTierScoreCodePrefixRule:
    prefix: str

    def check(self, item: StorageTierScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StorageTierScoreCodeLengthRule:
    max_length: int

    def check(self, item: StorageTierScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierScoreRequiredCodeRule:
    message: str

    def check(self, item: StorageTierScore) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierScoreTitleLengthRule:
    max_length: int

    def check(self, item: StorageTierScore) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierScoreValidator:
    """Runs every rule of a storage tier score."""

    rules: list[StorageTierScoreRule]

    def validate(self, item: StorageTierScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StorageTierScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StorageTierScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_storage_tier_score_validator() -> StorageTierScoreValidator:
    return StorageTierScoreValidator(
        rules=[StorageTierScoreCodePrefixRule(prefix="OPS"), StorageTierScoreCodeLengthRule(max_length=64), StorageTierScoreRequiredCodeRule(message="storage tier score needs a value"), StorageTierScoreTitleLengthRule(max_length=255)],
    )


class StorageTierScoreStore(Protocol):
    """Keeps storage tier scores by code."""

    def find(self, code: str) -> StorageTierScore | None: ...

    def save(self, item: StorageTierScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StorageTierScore]: ...


@dataclass
class MemoryStorageTierScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StorageTierScore]
    order: list[str]

    def find(self, code: str) -> StorageTierScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StorageTierScore) -> None:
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

    def list(self) -> list[StorageTierScore]:
        out: list[StorageTierScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_storage_tier_score_store() -> StorageTierScoreStore:
    return MemoryStorageTierScoreStore(items={}, order=[])


@dataclass
class CachedStorageTierScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStorageTierScoreStore
    entries: dict[str, StorageTierScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StorageTierScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StorageTierScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StorageTierScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StorageTierScore]:
        return self.inner.list()


def new_cached_storage_tier_score_store(
    inner: MemoryStorageTierScoreStore,
    ttl: int,
    clock: Clock,
) -> StorageTierScoreStore:
    return CachedStorageTierScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StorageTierScoreQuery:
    """Selects storage tier scores. Empty fields match all."""

    region: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: StorageTierScore) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StorageTierScore]) -> list[StorageTierScore]:
        matched: list[StorageTierScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_storage_tier_scores(store: StorageTierScoreStore, query: StorageTierScoreQuery) -> list[StorageTierScore]:
    return query.apply(store.list())


def probe_storage_tier_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("storage-tier-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_storage_tier_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_budget_groups_for_score(items: list[BudgetGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_storage_tier_scores_from_group(items: list[BudgetGroup]) -> list[StorageTierScore]:
    out: list[StorageTierScore] = []
    for item in items:
        derived = new_storage_tier_score(item.code + "-draft", item.label())
        out.append(derived)
    return out


def merge_storage_tier_score(item: StorageTierScore) -> str:
    return legacy_budget_entry_bucket(item.net_total())
