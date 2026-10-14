"""Strict cache entry targets: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class StrictCacheEntryTargetStatus(StrEnum):
    """Where a strict cache entry target is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StrictCacheEntryTarget:
    """One strict cache entry target, with what the planners need to act on it."""

    code: str
    title: str
    dataset_id: str
    owner_team: str
    watermark: int
    pinned: bool
    bytes_scanned: int
    drift: float
    status: StrictCacheEntryTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictCacheEntryTargetStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StrictCacheEntryTargetStatus) -> bool:
        match self.status:
            case StrictCacheEntryTargetStatus.PLANNED:
                return next_ == StrictCacheEntryTargetStatus.IN_PROGRESS
            case StrictCacheEntryTargetStatus.SCHEDULED:
                match next_:
                    case StrictCacheEntryTargetStatus.IN_PROGRESS:
                        return True
                return False
            case StrictCacheEntryTargetStatus.IN_PROGRESS:
                match next_:
                    case StrictCacheEntryTargetStatus.COMPLETED | StrictCacheEntryTargetStatus.CANCELLED:
                        return True
                return False
            case StrictCacheEntryTargetStatus.COMPLETED:
                match next_:
                    case StrictCacheEntryTargetStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictCacheEntryTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict cache entry target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_volume(self) -> float:
        return round(self.drift - float(self.bytes_scanned), 2)

    def copy(self) -> StrictCacheEntryTarget:
        return StrictCacheEntryTarget(
            code=self.code,
            title=self.title,
            dataset_id=self.dataset_id,
            owner_team=self.owner_team,
            watermark=self.watermark,
            pinned=self.pinned,
            bytes_scanned=self.bytes_scanned,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_strict_cache_entry_target(code: str, title: str) -> StrictCacheEntryTarget:
    """Starts a strict cache entry target in status planned."""
    return StrictCacheEntryTarget(
        code=code,
        title=title,
        dataset_id="",
        owner_team="",
        watermark=0,
        pinned=False,
        bytes_scanned=0,
        drift=0.0,
        status=StrictCacheEntryTargetStatus.PLANNED,
    )


class StrictCacheEntryTargetRule(Protocol):
    """A rule a strict cache entry target must pass. Check returns its problems, or none."""

    def check(self, item: StrictCacheEntryTarget) -> list[str]: ...


@dataclass
class StrictCacheEntryTargetTitleLengthRule:
    max_length: int

    def check(self, item: StrictCacheEntryTarget) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictCacheEntryTargetAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: StrictCacheEntryTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is not allowed"]
        return []


@dataclass
class StrictCacheEntryTargetBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: StrictCacheEntryTarget) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictCacheEntryTargetCodeLengthRule:
    max_length: int

    def check(self, item: StrictCacheEntryTarget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictCacheEntryTargetPinnedGuardRule:
    limit: int

    def check(self, item: StrictCacheEntryTarget) -> list[str]:
        if item.pinned and item.watermark > self.limit:
            return [f"watermark {item.watermark} exceeds {self.limit} while pinned"]
        return []


@dataclass
class StrictCacheEntryTargetValidator:
    """Runs every rule of a strict cache entry target."""

    rules: list[StrictCacheEntryTargetRule]

    def validate(self, item: StrictCacheEntryTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictCacheEntryTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictCacheEntryTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_cache_entry_target_validator() -> StrictCacheEntryTargetValidator:
    return StrictCacheEntryTargetValidator(
        rules=[StrictCacheEntryTargetTitleLengthRule(max_length=120), StrictCacheEntryTargetAllowedOwnerTeamRule(allowed=[]), StrictCacheEntryTargetBytesScannedRangeRule(min=80, max=86400), StrictCacheEntryTargetCodeLengthRule(max_length=16), StrictCacheEntryTargetPinnedGuardRule(limit=120)],
    )


class StrictCacheEntryTargetStore(Protocol):
    """Keeps strict cache entry targets by code."""

    def find(self, code: str) -> StrictCacheEntryTarget | None: ...

    def save(self, item: StrictCacheEntryTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictCacheEntryTarget]: ...


@dataclass
class MemoryStrictCacheEntryTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictCacheEntryTarget]
    order: list[str]

    def find(self, code: str) -> StrictCacheEntryTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictCacheEntryTarget) -> None:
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

    def list(self) -> list[StrictCacheEntryTarget]:
        out: list[StrictCacheEntryTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_cache_entry_target_store() -> StrictCacheEntryTargetStore:
    return MemoryStrictCacheEntryTargetStore(items={}, order=[])


@dataclass
class CachedStrictCacheEntryTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictCacheEntryTargetStore
    entries: dict[str, StrictCacheEntryTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictCacheEntryTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictCacheEntryTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictCacheEntryTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictCacheEntryTarget]:
        return self.inner.list()


def new_cached_strict_cache_entry_target_store(
    inner: MemoryStrictCacheEntryTargetStore,
    ttl: int,
    clock: Clock,
) -> StrictCacheEntryTargetStore:
    return CachedStrictCacheEntryTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictCacheEntryTargetQuery:
    """Selects strict cache entry targets. Empty fields match all."""

    owner_team: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictCacheEntryTarget) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictCacheEntryTarget]) -> list[StrictCacheEntryTarget]:
        matched: list[StrictCacheEntryTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_cache_entry_targets(
    store: StrictCacheEntryTargetStore,
    query: StrictCacheEntryTargetQuery,
) -> list[StrictCacheEntryTarget]:
    return query.apply(store.list())


def merge_strict_cache_entry_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_strict_cache_entry_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-cache-entry-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def strict_cache_entry_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 71226.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 71226.0:
            break
        spent += amount
        accepted += 1
    return accepted


def strict_cache_entry_target_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
