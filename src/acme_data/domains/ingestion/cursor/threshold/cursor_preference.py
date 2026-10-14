"""Cursor preferences: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CursorPreferenceStatus(StrEnum):
    """Where a cursor preference is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CursorPreference:
    """A cursor preference as the cursor team keeps it."""

    code: str
    title: str
    archived: bool
    revision: int
    capacity: int
    name: str
    status: CursorPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorPreferenceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CursorPreferenceStatus) -> bool:
        match self.status:
            case CursorPreferenceStatus.OPEN:
                match next_:
                    case CursorPreferenceStatus.ARCHIVED:
                        return True
                return False
            case CursorPreferenceStatus.IN_REVIEW:
                match next_:
                    case CursorPreferenceStatus.RESOLVED | CursorPreferenceStatus.ARCHIVED:
                        return True
                return False
            case CursorPreferenceStatus.RESOLVED:
                match next_:
                    case CursorPreferenceStatus.REOPENED:
                        return True
                return False
            case CursorPreferenceStatus.REOPENED:
                return next_ == CursorPreferenceStatus.ARCHIVED
        return False

    def move_to(self, next_: CursorPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_exposure(self) -> float:
        return round(float(self.capacity) * float(self.revision), 2)

    def copy(self) -> CursorPreference:
        return CursorPreference(
            code=self.code,
            title=self.title,
            archived=self.archived,
            revision=self.revision,
            capacity=self.capacity,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_cursor_preference(code: str, title: str) -> CursorPreference:
    """Starts a cursor preference in status open."""
    return CursorPreference(
        code=code,
        title=title,
        archived=False,
        revision=0,
        capacity=0,
        name="",
        status=CursorPreferenceStatus.OPEN,
    )


class CursorPreferenceRule(Protocol):
    """A rule a cursor preference must pass. Check returns its problems, or none."""

    def check(self, item: CursorPreference) -> list[str]: ...


@dataclass
class CursorPreferenceCapacityRangeRule:
    min: int
    max: int

    def check(self, item: CursorPreference) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CursorPreferenceAllowedNameRule:
    allowed: list[str]

    def check(self, item: CursorPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is stale"]
        return []


@dataclass
class CursorPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: CursorPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CursorPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: CursorPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorPreferenceRequiredCodeRule:
    message: str

    def check(self, item: CursorPreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorPreferenceTitleLengthRule:
    max_length: int

    def check(self, item: CursorPreference) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorPreferenceValidator:
    """Runs every rule of a cursor preference."""

    rules: list[CursorPreferenceRule]

    def validate(self, item: CursorPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CursorPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_preference_validator() -> CursorPreferenceValidator:
    return CursorPreferenceValidator(
        rules=[CursorPreferenceCapacityRangeRule(min=32, max=64), CursorPreferenceAllowedNameRule(allowed=["pending", "pending", "seasonal"]), CursorPreferenceCodePrefixRule(prefix="ACM"), CursorPreferenceCodeLengthRule(max_length=64), CursorPreferenceRequiredCodeRule(message="cursor preference needs this field"), CursorPreferenceTitleLengthRule(max_length=64)],
    )


class CursorPreferenceStore(Protocol):
    """Keeps cursor preferences by code."""

    def find(self, code: str) -> CursorPreference | None: ...

    def save(self, item: CursorPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CursorPreference]: ...


@dataclass
class MemoryCursorPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CursorPreference]
    order: list[str]

    def find(self, code: str) -> CursorPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CursorPreference) -> None:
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

    def list(self) -> list[CursorPreference]:
        out: list[CursorPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cursor_preference_store() -> CursorPreferenceStore:
    return MemoryCursorPreferenceStore(items={}, order=[])


@dataclass
class CachedCursorPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCursorPreferenceStore
    entries: dict[str, CursorPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CursorPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CursorPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CursorPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CursorPreference]:
        return self.inner.list()


def new_cached_cursor_preference_store(
    inner: MemoryCursorPreferenceStore,
    ttl: int,
    clock: Clock,
) -> CursorPreferenceStore:
    return CachedCursorPreferenceStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CursorPreferenceQuery:
    """Selects cursor preferences. Empty fields match all."""

    title: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: CursorPreference) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CursorPreference]) -> list[CursorPreference]:
        matched: list[CursorPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cursor_preferences(store: CursorPreferenceStore, query: CursorPreferenceQuery) -> list[CursorPreference]:
    return query.apply(store.list())


@dataclass
class CursorPreferenceView:
    """How screens and exports show a cursor preference."""

    code: str
    title: str
    archived: str
    revision: str
    capacity_text: str
    name: str
    status_label: str


def to_cursor_preference_view(item: CursorPreference) -> CursorPreferenceView:
    return CursorPreferenceView(
        code=truncate(item.code, 64),
        title=item.title,
        archived=f"{item.archived}",
        revision=str(item.revision),
        capacity_text=str(item.capacity),
        name=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_cursor_preference_views(items: list[CursorPreference]) -> list[CursorPreferenceView]:
    views: list[CursorPreferenceView] = []
    for item in items:
        views.append(to_cursor_preference_view(item))
    return views


def sum_cursor_preference_view(view: CursorPreferenceView) -> float:
    parsed_revision = int(view.revision)
    parsed_capacity = int(view.capacity_text)
    return float(parsed_revision) + float(parsed_capacity)


def cursor_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def probe_cursor_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cursor-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
