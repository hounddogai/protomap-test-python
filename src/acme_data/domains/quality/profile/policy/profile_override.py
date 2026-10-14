"""Profile overrides: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ProfileOverrideStatus(StrEnum):
    """Where a profile override is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ProfileOverride:
    """One profile override, with what the planners need to act on it."""

    code: str
    title: str
    tags: list[str]
    segment: str
    locale: str
    attempts: int
    status: ProfileOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileOverrideStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ProfileOverrideStatus) -> bool:
        match self.status:
            case ProfileOverrideStatus.OPEN:
                match next_:
                    case ProfileOverrideStatus.IN_REVIEW:
                        return True
                return False
            case ProfileOverrideStatus.IN_REVIEW:
                match next_:
                    case ProfileOverrideStatus.RESOLVED | ProfileOverrideStatus.ARCHIVED:
                        return True
                return False
            case ProfileOverrideStatus.RESOLVED:
                return next_ == ProfileOverrideStatus.REOPENED
            case ProfileOverrideStatus.REOPENED:
                match next_:
                    case ProfileOverrideStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ProfileOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.attempts)

    def copy(self) -> ProfileOverride:
        return ProfileOverride(
            code=self.code,
            title=self.title,
            tags=self.tags,
            segment=self.segment,
            locale=self.locale,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_profile_override(code: str, title: str) -> ProfileOverride:
    """Starts a profile override in status open."""
    return ProfileOverride(
        code=code,
        title=title,
        tags=[],
        segment="",
        locale="",
        attempts=0,
        status=ProfileOverrideStatus.OPEN,
    )


class ProfileOverrideRule(Protocol):
    """A rule a profile override must pass. Check returns its problems, or none."""

    def check(self, item: ProfileOverride) -> list[str]: ...


@dataclass
class ProfileOverrideAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: ProfileOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is unknown"]
        return []


@dataclass
class ProfileOverrideCodeLengthRule:
    max_length: int

    def check(self, item: ProfileOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileOverrideCodePrefixRule:
    prefix: str

    def check(self, item: ProfileOverride) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ProfileOverrideTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: ProfileOverride) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class ProfileOverrideValidator:
    """Runs every rule of a profile override."""

    rules: list[ProfileOverrideRule]

    def validate(self, item: ProfileOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ProfileOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfileOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_override_validator() -> ProfileOverrideValidator:
    return ProfileOverrideValidator(
        rules=[ProfileOverrideAllowedLocaleRule(allowed=[]), ProfileOverrideCodeLengthRule(max_length=80), ProfileOverrideCodePrefixRule(prefix="OPS"), ProfileOverrideTagsLimitRule(max_count=64, banned=["weighted", "batched"])],
    )


class ProfileOverrideStore(Protocol):
    """Keeps profile overrides by code."""

    def find(self, code: str) -> ProfileOverride | None: ...

    def save(self, item: ProfileOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ProfileOverride]: ...


@dataclass
class MemoryProfileOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ProfileOverride]
    order: list[str]

    def find(self, code: str) -> ProfileOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ProfileOverride) -> None:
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

    def list(self) -> list[ProfileOverride]:
        out: list[ProfileOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_profile_override_store() -> ProfileOverrideStore:
    return MemoryProfileOverrideStore(items={}, order=[])


@dataclass
class CachedProfileOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryProfileOverrideStore
    entries: dict[str, ProfileOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ProfileOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ProfileOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ProfileOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ProfileOverride]:
        return self.inner.list()


def new_cached_profile_override_store(
    inner: MemoryProfileOverrideStore,
    ttl: int,
    clock: Clock,
) -> ProfileOverrideStore:
    return CachedProfileOverrideStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ProfileOverrideQuery:
    """Selects profile overrides. Empty fields match all."""

    segment: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: ProfileOverride) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ProfileOverride]) -> list[ProfileOverride]:
        matched: list[ProfileOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_profile_overrides(store: ProfileOverrideStore, query: ProfileOverrideQuery) -> list[ProfileOverride]:
    return query.apply(store.list())


@dataclass
class ProfileOverrideCoordinator:
    """Moves profile overrides through their life cycle and keeps a journal of what it did."""

    store: ProfileOverrideStore
    validator: ProfileOverrideValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile override {code} not found")
        self.validator.require_valid(item)
        item.move_to(ProfileOverrideStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ProfileOverrideStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_profile_override_coordinator(store: ProfileOverrideStore, clock: Clock) -> ProfileOverrideCoordinator:
    return ProfileOverrideCoordinator(
        store=store,
        validator=default_profile_override_validator(),
        clock=clock,
        journal=[],
    )


def classify_profile_override(score: float) -> str:
    """Names the band a profile override score falls in."""
    if score < 49.0:
        return "high"
    if score < 65.4:
        return "ok"
    if score < 72.6:
        return "watch"
    if score < 78.4:
        return "medium"
    return "low"


def probe_profile_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("profile-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_profile_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def profile_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 85077.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 85077.0:
            break
        spent += amount
        accepted += 1
    return accepted
