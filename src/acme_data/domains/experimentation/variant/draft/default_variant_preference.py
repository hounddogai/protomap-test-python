"""Default variant preferences: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class DefaultVariantPreferenceStatus(StrEnum):
    """Where a default variant preference is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DefaultVariantPreference:
    """A default variant preference as the variant team keeps it."""

    code: str
    title: str
    budget: float
    floor_value: float
    country: str
    status: DefaultVariantPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultVariantPreferenceStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DefaultVariantPreferenceStatus) -> bool:
        match self.status:
            case DefaultVariantPreferenceStatus.PROPOSED:
                return next_ == DefaultVariantPreferenceStatus.APPROVED
            case DefaultVariantPreferenceStatus.APPROVED:
                match next_:
                    case DefaultVariantPreferenceStatus.REJECTED:
                        return True
                return False
            case DefaultVariantPreferenceStatus.REJECTED:
                return next_ == DefaultVariantPreferenceStatus.WITHDRAWN
        return False

    def move_to(self, next_: DefaultVariantPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default variant preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_value(self) -> float:
        return round(self.budget - self.floor_value, 2)

    def copy(self) -> DefaultVariantPreference:
        return DefaultVariantPreference(
            code=self.code,
            title=self.title,
            budget=self.budget,
            floor_value=self.floor_value,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_default_variant_preference(code: str, title: str) -> DefaultVariantPreference:
    """Starts a default variant preference in status proposed."""
    return DefaultVariantPreference(
        code=code,
        title=title,
        budget=0.0,
        floor_value=0.0,
        country="",
        status=DefaultVariantPreferenceStatus.PROPOSED,
    )


class DefaultVariantPreferenceRule(Protocol):
    """A rule a default variant preference must pass. Check returns its problems, or none."""

    def check(self, item: DefaultVariantPreference) -> list[str]: ...


@dataclass
class DefaultVariantPreferenceRequiredTitleRule:
    message: str

    def check(self, item: DefaultVariantPreference) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultVariantPreferenceTitleLengthRule:
    max_length: int

    def check(self, item: DefaultVariantPreference) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultVariantPreferenceAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DefaultVariantPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class DefaultVariantPreferenceValidator:
    """Runs every rule of a default variant preference."""

    rules: list[DefaultVariantPreferenceRule]

    def validate(self, item: DefaultVariantPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultVariantPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultVariantPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_variant_preference_validator() -> DefaultVariantPreferenceValidator:
    return DefaultVariantPreferenceValidator(
        rules=[DefaultVariantPreferenceRequiredTitleRule(message="default variant preference needs an entry"), DefaultVariantPreferenceTitleLengthRule(max_length=80), DefaultVariantPreferenceAllowedCodeRule(allowed=["adaptive", "pending"])],
    )


class DefaultVariantPreferenceStore(Protocol):
    """Keeps default variant preferences by code."""

    def find(self, code: str) -> DefaultVariantPreference | None: ...

    def save(self, item: DefaultVariantPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultVariantPreference]: ...


@dataclass
class MemoryDefaultVariantPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultVariantPreference]
    order: list[str]

    def find(self, code: str) -> DefaultVariantPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultVariantPreference) -> None:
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

    def list(self) -> list[DefaultVariantPreference]:
        out: list[DefaultVariantPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_variant_preference_store() -> DefaultVariantPreferenceStore:
    return MemoryDefaultVariantPreferenceStore(items={}, order=[])


@dataclass
class CachedDefaultVariantPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultVariantPreferenceStore
    entries: dict[str, DefaultVariantPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultVariantPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultVariantPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultVariantPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultVariantPreference]:
        return self.inner.list()


def new_cached_default_variant_preference_store(
    inner: MemoryDefaultVariantPreferenceStore,
    ttl: int,
    clock: Clock,
) -> DefaultVariantPreferenceStore:
    return CachedDefaultVariantPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultVariantPreferenceQuery:
    """Selects default variant preferences. Empty fields match all."""

    country: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultVariantPreference) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultVariantPreference]) -> list[DefaultVariantPreference]:
        matched: list[DefaultVariantPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_variant_preferences(
    store: DefaultVariantPreferenceStore,
    query: DefaultVariantPreferenceQuery,
) -> list[DefaultVariantPreference]:
    return query.apply(store.list())


@dataclass
class DefaultVariantPreferenceManager:
    """Moves default variant preferences through their life cycle and keeps a journal of what it did."""

    store: DefaultVariantPreferenceStore
    validator: DefaultVariantPreferenceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default variant preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultVariantPreferenceStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default variant preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultVariantPreferenceStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_default_variant_preference_manager(
    store: DefaultVariantPreferenceStore,
    clock: Clock,
) -> DefaultVariantPreferenceManager:
    return DefaultVariantPreferenceManager(
        store=store,
        validator=default_default_variant_preference_validator(),
        clock=clock,
        journal=[],
    )


def merge_default_variant_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_default_variant_preference(score: float) -> str:
    """Names the band a default variant preference score falls in."""
    if score < 5.0:
        return "critical"
    if score < 31.9:
        return "minimal"
    if score < 95.4:
        return "elevated"
    return "medium"


def default_variant_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 67406.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 67406.0:
            break
        spent += amount
        accepted += 1
    return accepted


def default_variant_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400
