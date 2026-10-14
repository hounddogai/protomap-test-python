"""Profile baselines: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ProfileBaselineStatus(StrEnum):
    """Where a profile baseline is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ProfileBaseline:
    """The record of a profile baseline and its current status."""

    code: str
    name: str
    category: str
    tags: list[str]
    phone: str
    updated_at: int
    column: str
    weight: float
    version: int
    bytes_scanned: int
    status: ProfileBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileBaselineStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ProfileBaselineStatus) -> bool:
        match self.status:
            case ProfileBaselineStatus.CREATED:
                return next_ == ProfileBaselineStatus.PUBLISHED
            case ProfileBaselineStatus.VALIDATED:
                return next_ == ProfileBaselineStatus.PUBLISHED
            case ProfileBaselineStatus.PUBLISHED:
                return next_ == ProfileBaselineStatus.RETIRED
        return False

    def move_to(self, next_: ProfileBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_exposure(self) -> float:
        return round(self.weight * float(self.updated_at), 2)

    def copy(self) -> ProfileBaseline:
        return ProfileBaseline(
            code=self.code,
            name=self.name,
            category=self.category,
            tags=self.tags,
            phone=self.phone,
            updated_at=self.updated_at,
            column=self.column,
            weight=self.weight,
            version=self.version,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_profile_baseline(code: str, name: str) -> ProfileBaseline:
    """Starts a profile baseline in status created."""
    return ProfileBaseline(
        code=code,
        name=name,
        category="",
        tags=[],
        phone="",
        updated_at=0,
        column="",
        weight=0.0,
        version=0,
        bytes_scanned=0,
        status=ProfileBaselineStatus.CREATED,
    )


class ProfileBaselineRule(Protocol):
    """A rule a profile baseline must pass. Check returns its problems, or none."""

    def check(self, item: ProfileBaseline) -> list[str]: ...


@dataclass
class ProfileBaselineCodePrefixRule:
    prefix: str

    def check(self, item: ProfileBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ProfileBaselineWeightRangeRule:
    min: float
    max: float

    def check(self, item: ProfileBaseline) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class ProfileBaselineUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ProfileBaseline) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ProfileBaselineValidator:
    """Runs every rule of a profile baseline."""

    rules: list[ProfileBaselineRule]

    def validate(self, item: ProfileBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ProfileBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfileBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_baseline_validator() -> ProfileBaselineValidator:
    return ProfileBaselineValidator(
        rules=[ProfileBaselineCodePrefixRule(prefix="REF"), ProfileBaselineWeightRangeRule(min=1.5, max=645.9), ProfileBaselineUpdatedAtRangeRule(min=80, max=3600)],
    )


class ProfileBaselineStore(Protocol):
    """Keeps profile baselines by code."""

    def find(self, code: str) -> ProfileBaseline | None: ...

    def save(self, item: ProfileBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ProfileBaseline]: ...


@dataclass
class MemoryProfileBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ProfileBaseline]
    order: list[str]

    def find(self, code: str) -> ProfileBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ProfileBaseline) -> None:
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

    def list(self) -> list[ProfileBaseline]:
        out: list[ProfileBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_profile_baseline_store() -> ProfileBaselineStore:
    return MemoryProfileBaselineStore(items={}, order=[])


@dataclass
class CachedProfileBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryProfileBaselineStore
    entries: dict[str, ProfileBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ProfileBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ProfileBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ProfileBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ProfileBaseline]:
        return self.inner.list()


def new_cached_profile_baseline_store(
    inner: MemoryProfileBaselineStore,
    ttl: int,
    clock: Clock,
) -> ProfileBaselineStore:
    return CachedProfileBaselineStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ProfileBaselineQuery:
    """Selects profile baselines. Empty fields match all."""

    category: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ProfileBaseline) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ProfileBaseline]) -> list[ProfileBaseline]:
        matched: list[ProfileBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_profile_baselines(store: ProfileBaselineStore, query: ProfileBaselineQuery) -> list[ProfileBaseline]:
    return query.apply(store.list())


@dataclass
class ProfileBaselineView:
    """How screens and exports show a profile baseline."""

    code: str
    name: str
    category: str
    phone_text: str
    updated_at_text: str
    column: str
    weight: str
    version: str
    bytes_scanned: str
    status_label: str


def to_profile_baseline_view(item: ProfileBaseline) -> ProfileBaselineView:
    return ProfileBaselineView(
        code=item.code,
        name=item.name,
        category=truncate(item.category, 120),
        phone_text=item.phone,
        updated_at_text=str(item.updated_at),
        column=truncate(item.column, 120),
        weight=format(item.weight, ".2f"),
        version=str(item.version),
        bytes_scanned=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_profile_baseline_views(items: list[ProfileBaseline]) -> list[ProfileBaselineView]:
    views: list[ProfileBaselineView] = []
    for item in items:
        views.append(to_profile_baseline_view(item))
    return views


def sum_profile_baseline_view(view: ProfileBaselineView) -> float:
    parsed_updated_at = int(view.updated_at_text)
    parsed_weight = float(view.weight)
    parsed_version = int(view.version)
    return float(parsed_updated_at) + parsed_weight + float(parsed_version)


@dataclass
class ProfileBaselineManager:
    """Moves profile baselines through their life cycle and keeps a journal of what it did."""

    store: ProfileBaselineStore
    validator: ProfileBaselineValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(ProfileBaselineStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ProfileBaselineStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_profile_baseline_manager(store: ProfileBaselineStore, clock: Clock) -> ProfileBaselineManager:
    return ProfileBaselineManager(
        store=store,
        validator=default_profile_baseline_validator(),
        clock=clock,
        journal=[],
    )


def profile_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 75710.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 75710.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_profile_baseline(score: float) -> str:
    """Names the band a profile baseline score falls in."""
    if score < 17.8:
        return "watch"
    if score < 81.2:
        return "low"
    if score < 89.7:
        return "ok"
    if score < 93.3:
        return "medium"
    return "minimal"


def merge_profile_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_profile_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("profile-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
