"""Profile entries: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ProfileEntryStatus(StrEnum):
    """Where a profile entry is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ProfileEntry:
    """A profile entry as the profile team keeps it."""

    code: str
    title: str
    rate: float
    freshness_hours: int
    ratio: float
    bytes_scanned: int
    status: ProfileEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileEntryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ProfileEntryStatus) -> bool:
        match self.status:
            case ProfileEntryStatus.PLANNED:
                match next_:
                    case ProfileEntryStatus.CANCELLED:
                        return True
                return False
            case ProfileEntryStatus.SCHEDULED:
                match next_:
                    case ProfileEntryStatus.IN_PROGRESS | ProfileEntryStatus.CANCELLED:
                        return True
                return False
            case ProfileEntryStatus.IN_PROGRESS:
                return next_ == ProfileEntryStatus.COMPLETED or next_ == ProfileEntryStatus.CANCELLED
            case ProfileEntryStatus.COMPLETED:
                return next_ == ProfileEntryStatus.CANCELLED
        return False

    def move_to(self, next_: ProfileEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_volume(self) -> float:
        return round(float(self.bytes_scanned) + self.rate, 2)

    def copy(self) -> ProfileEntry:
        return ProfileEntry(
            code=self.code,
            title=self.title,
            rate=self.rate,
            freshness_hours=self.freshness_hours,
            ratio=self.ratio,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_profile_entry(code: str, title: str) -> ProfileEntry:
    """Starts a profile entry in status planned."""
    return ProfileEntry(
        code=code,
        title=title,
        rate=0.0,
        freshness_hours=0,
        ratio=0.0,
        bytes_scanned=0,
        status=ProfileEntryStatus.PLANNED,
    )


class ProfileEntryRule(Protocol):
    """A rule a profile entry must pass. Check returns its problems, or none."""

    def check(self, item: ProfileEntry) -> list[str]: ...


@dataclass
class ProfileEntryCodeLengthRule:
    max_length: int

    def check(self, item: ProfileEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileEntryRequiredTitleRule:
    message: str

    def check(self, item: ProfileEntry) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileEntryBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: ProfileEntry) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class ProfileEntryRateRangeRule:
    min: float
    max: float

    def check(self, item: ProfileEntry) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class ProfileEntryCodePrefixRule:
    prefix: str

    def check(self, item: ProfileEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ProfileEntryAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ProfileEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is out of range"]
        return []


@dataclass
class ProfileEntryValidator:
    """Runs every rule of a profile entry."""

    rules: list[ProfileEntryRule]

    def validate(self, item: ProfileEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ProfileEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfileEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_entry_validator() -> ProfileEntryValidator:
    return ProfileEntryValidator(
        rules=[ProfileEntryCodeLengthRule(max_length=120), ProfileEntryRequiredTitleRule(message="profile entry needs a value"), ProfileEntryBytesScannedRangeRule(min=32, max=86400), ProfileEntryRateRangeRule(min=8.1, max=4275.3), ProfileEntryCodePrefixRule(prefix="OPS"), ProfileEntryAllowedTitleRule(allowed=["manual"])],
    )


class ProfileEntryStore(Protocol):
    """Keeps profile entries by code."""

    def find(self, code: str) -> ProfileEntry | None: ...

    def save(self, item: ProfileEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ProfileEntry]: ...


@dataclass
class MemoryProfileEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ProfileEntry]
    order: list[str]

    def find(self, code: str) -> ProfileEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ProfileEntry) -> None:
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

    def list(self) -> list[ProfileEntry]:
        out: list[ProfileEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_profile_entry_store() -> ProfileEntryStore:
    return MemoryProfileEntryStore(items={}, order=[])


@dataclass
class CachedProfileEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryProfileEntryStore
    entries: dict[str, ProfileEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ProfileEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ProfileEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ProfileEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ProfileEntry]:
        return self.inner.list()


def new_cached_profile_entry_store(inner: MemoryProfileEntryStore, ttl: int, clock: Clock) -> ProfileEntryStore:
    return CachedProfileEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ProfileEntryQuery:
    """Selects profile entries. Empty fields match all."""

    title: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: ProfileEntry) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ProfileEntry]) -> list[ProfileEntry]:
        matched: list[ProfileEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_profile_entries(store: ProfileEntryStore, query: ProfileEntryQuery) -> list[ProfileEntry]:
    return query.apply(store.list())


def merge_profile_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_profile_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("profile-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_profile_entry_code(code: str) -> str:
    """Puts a profile entry code in its canonical PE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PE-"):
        return clean
    return f"PE-{clean.replace(' ', '-')}"


def profile_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.05
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
