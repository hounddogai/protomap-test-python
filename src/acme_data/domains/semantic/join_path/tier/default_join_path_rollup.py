"""Default join path rollups: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.summary.cache_entry_checkpoint import CacheEntryCheckpoint
from acme_data.domains.semantic.cache_entry.summary.cache_entry_summary import classify_cache_entry_summary
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class DefaultJoinPathRollupStatus(StrEnum):
    """Where a default join path rollup is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DefaultJoinPathRollup:
    """The record of a default join path rollup and its current status."""

    code: str
    name: str
    owner_team: str
    pinned: bool
    attributes: dict[str, str]
    score: float
    status: DefaultJoinPathRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultJoinPathRollupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DefaultJoinPathRollupStatus) -> bool:
        match self.status:
            case DefaultJoinPathRollupStatus.PLANNED:
                return next_ == DefaultJoinPathRollupStatus.COMPLETED
            case DefaultJoinPathRollupStatus.SCHEDULED:
                match next_:
                    case DefaultJoinPathRollupStatus.COMPLETED | DefaultJoinPathRollupStatus.CANCELLED:
                        return True
                return False
            case DefaultJoinPathRollupStatus.IN_PROGRESS:
                match next_:
                    case DefaultJoinPathRollupStatus.COMPLETED | DefaultJoinPathRollupStatus.CANCELLED:
                        return True
                return False
            case DefaultJoinPathRollupStatus.COMPLETED:
                match next_:
                    case DefaultJoinPathRollupStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultJoinPathRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default join path rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> DefaultJoinPathRollup:
        return DefaultJoinPathRollup(
            code=self.code,
            name=self.name,
            owner_team=self.owner_team,
            pinned=self.pinned,
            attributes=self.attributes,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_default_join_path_rollup(code: str, name: str) -> DefaultJoinPathRollup:
    """Starts a default join path rollup in status planned."""
    return DefaultJoinPathRollup(
        code=code,
        name=name,
        owner_team="",
        pinned=False,
        attributes={},
        score=0.0,
        status=DefaultJoinPathRollupStatus.PLANNED,
    )


class DefaultJoinPathRollupRule(Protocol):
    """A rule a default join path rollup must pass. Check returns its problems, or none."""

    def check(self, item: DefaultJoinPathRollup) -> list[str]: ...


@dataclass
class DefaultJoinPathRollupPinnedGuardRule:
    limit: float

    def check(self, item: DefaultJoinPathRollup) -> list[str]:
        if item.pinned and item.score > self.limit:
            return [f"score {item.score} exceeds {self.limit} while pinned"]
        return []


@dataclass
class DefaultJoinPathRollupCodePrefixRule:
    prefix: str

    def check(self, item: DefaultJoinPathRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultJoinPathRollupOwnerTeamLengthRule:
    max_length: int

    def check(self, item: DefaultJoinPathRollup) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultJoinPathRollupRequiredOwnerTeamRule:
    message: str

    def check(self, item: DefaultJoinPathRollup) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultJoinPathRollupCodeLengthRule:
    max_length: int

    def check(self, item: DefaultJoinPathRollup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultJoinPathRollupScoreRangeRule:
    min: float
    max: float

    def check(self, item: DefaultJoinPathRollup) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class DefaultJoinPathRollupValidator:
    """Runs every rule of a default join path rollup."""

    rules: list[DefaultJoinPathRollupRule]

    def validate(self, item: DefaultJoinPathRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultJoinPathRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultJoinPathRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_join_path_rollup_validator() -> DefaultJoinPathRollupValidator:
    return DefaultJoinPathRollupValidator(
        rules=[DefaultJoinPathRollupPinnedGuardRule(limit=9.7), DefaultJoinPathRollupCodePrefixRule(prefix="REF"), DefaultJoinPathRollupOwnerTeamLengthRule(max_length=16), DefaultJoinPathRollupRequiredOwnerTeamRule(message="default join path rollup needs an entry"), DefaultJoinPathRollupCodeLengthRule(max_length=3600), DefaultJoinPathRollupScoreRangeRule(min=3.8, max=2136.7)],
    )


class DefaultJoinPathRollupStore(Protocol):
    """Keeps default join path rollups by code."""

    def find(self, code: str) -> DefaultJoinPathRollup | None: ...

    def save(self, item: DefaultJoinPathRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultJoinPathRollup]: ...


@dataclass
class MemoryDefaultJoinPathRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultJoinPathRollup]
    order: list[str]

    def find(self, code: str) -> DefaultJoinPathRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultJoinPathRollup) -> None:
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

    def list(self) -> list[DefaultJoinPathRollup]:
        out: list[DefaultJoinPathRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_join_path_rollup_store() -> DefaultJoinPathRollupStore:
    return MemoryDefaultJoinPathRollupStore(items={}, order=[])


@dataclass
class CachedDefaultJoinPathRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultJoinPathRollupStore
    entries: dict[str, DefaultJoinPathRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultJoinPathRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultJoinPathRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultJoinPathRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultJoinPathRollup]:
        return self.inner.list()


def new_cached_default_join_path_rollup_store(
    inner: MemoryDefaultJoinPathRollupStore,
    ttl: int,
    clock: Clock,
) -> DefaultJoinPathRollupStore:
    return CachedDefaultJoinPathRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultJoinPathRollupQuery:
    """Selects default join path rollups. Empty fields match all."""

    owner_team: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultJoinPathRollup) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultJoinPathRollup]) -> list[DefaultJoinPathRollup]:
        matched: list[DefaultJoinPathRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_join_path_rollups(
    store: DefaultJoinPathRollupStore,
    query: DefaultJoinPathRollupQuery,
) -> list[DefaultJoinPathRollup]:
    return query.apply(store.list())


@dataclass
class DefaultJoinPathRollupCoordinator:
    """Moves default join path rollups through their life cycle and keeps a journal of what it did."""

    store: DefaultJoinPathRollupStore
    validator: DefaultJoinPathRollupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default join path rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultJoinPathRollupStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default join path rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultJoinPathRollupStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_default_join_path_rollup_coordinator(
    store: DefaultJoinPathRollupStore,
    clock: Clock,
) -> DefaultJoinPathRollupCoordinator:
    return DefaultJoinPathRollupCoordinator(
        store=store,
        validator=default_default_join_path_rollup_validator(),
        clock=clock,
        journal=[],
    )


def default_join_path_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.49
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_default_join_path_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_default_join_path_rollup(score: float) -> str:
    """Names the band a default join path rollup score falls in."""
    if score < 19.7:
        return "medium"
    if score < 23.3:
        return "elevated"
    if score < 45.8:
        return "critical"
    if score < 63.2:
        return "minimal"
    return "low"


def default_join_path_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def summarize_cache_entry_checkpoints_for_rollup(items: list[CacheEntryCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_default_join_path_rollups_from_checkpoint(
    items: list[CacheEntryCheckpoint],
) -> list[DefaultJoinPathRollup]:
    out: list[DefaultJoinPathRollup] = []
    for item in items:
        derived = new_default_join_path_rollup(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def estimate_default_join_path_rollup(item: DefaultJoinPathRollup) -> str:
    return classify_cache_entry_summary(item.measured_value())
