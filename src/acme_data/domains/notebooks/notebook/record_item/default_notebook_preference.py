"""Default notebook preferences: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class DefaultNotebookPreferenceStatus(StrEnum):
    """Where a default notebook preference is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DefaultNotebookPreference:
    """The record of a default notebook preference and its current status."""

    code: str
    title: str
    window_days: int
    grace_days: int
    threshold: float
    archived: bool
    row_count: int
    segment: str
    null_ratio: float
    sample_rate: float
    margin: float
    status: DefaultNotebookPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultNotebookPreferenceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DefaultNotebookPreferenceStatus) -> bool:
        match self.status:
            case DefaultNotebookPreferenceStatus.DRAFT:
                match next_:
                    case DefaultNotebookPreferenceStatus.PENDING | DefaultNotebookPreferenceStatus.CLOSED:
                        return True
                return False
            case DefaultNotebookPreferenceStatus.PENDING:
                return next_ == DefaultNotebookPreferenceStatus.CLOSED
            case DefaultNotebookPreferenceStatus.ACTIVE:
                match next_:
                    case DefaultNotebookPreferenceStatus.SUSPENDED | DefaultNotebookPreferenceStatus.CLOSED:
                        return True
                return False
            case DefaultNotebookPreferenceStatus.SUSPENDED:
                match next_:
                    case DefaultNotebookPreferenceStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultNotebookPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default notebook preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'default notebook preference'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.grace_days) - self.threshold, 2)

    def copy(self) -> DefaultNotebookPreference:
        return DefaultNotebookPreference(
            code=self.code,
            title=self.title,
            window_days=self.window_days,
            grace_days=self.grace_days,
            threshold=self.threshold,
            archived=self.archived,
            row_count=self.row_count,
            segment=self.segment,
            null_ratio=self.null_ratio,
            sample_rate=self.sample_rate,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_default_notebook_preference(code: str, title: str) -> DefaultNotebookPreference:
    """Starts a default notebook preference in status draft."""
    return DefaultNotebookPreference(
        code=code,
        title=title,
        window_days=0,
        grace_days=0,
        threshold=0.0,
        archived=False,
        row_count=0,
        segment="",
        null_ratio=0.0,
        sample_rate=0.0,
        margin=0.0,
        status=DefaultNotebookPreferenceStatus.DRAFT,
    )


class DefaultNotebookPreferenceRule(Protocol):
    """A rule a default notebook preference must pass. Check returns its problems, or none."""

    def check(self, item: DefaultNotebookPreference) -> list[str]: ...


@dataclass
class DefaultNotebookPreferenceAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DefaultNotebookPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class DefaultNotebookPreferenceWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: DefaultNotebookPreference) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class DefaultNotebookPreferenceArchivedGuardRule:
    limit: int

    def check(self, item: DefaultNotebookPreference) -> list[str]:
        if item.archived and item.window_days > self.limit:
            return [f"window days {item.window_days} exceeds {self.limit} while archived"]
        return []


@dataclass
class DefaultNotebookPreferenceValidator:
    """Runs every rule of a default notebook preference."""

    rules: list[DefaultNotebookPreferenceRule]

    def validate(self, item: DefaultNotebookPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultNotebookPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultNotebookPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_notebook_preference_validator() -> DefaultNotebookPreferenceValidator:
    return DefaultNotebookPreferenceValidator(
        rules=[DefaultNotebookPreferenceAllowedCodeRule(allowed=["pending", "scheduled", "global"]), DefaultNotebookPreferenceWindowDaysRangeRule(min=32, max=86400), DefaultNotebookPreferenceArchivedGuardRule(limit=32)],
    )


class DefaultNotebookPreferenceStore(Protocol):
    """Keeps default notebook preferences by code."""

    def find(self, code: str) -> DefaultNotebookPreference | None: ...

    def save(self, item: DefaultNotebookPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultNotebookPreference]: ...


@dataclass
class MemoryDefaultNotebookPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultNotebookPreference]
    order: list[str]

    def find(self, code: str) -> DefaultNotebookPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultNotebookPreference) -> None:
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

    def list(self) -> list[DefaultNotebookPreference]:
        out: list[DefaultNotebookPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_notebook_preference_store() -> DefaultNotebookPreferenceStore:
    return MemoryDefaultNotebookPreferenceStore(items={}, order=[])


@dataclass
class CachedDefaultNotebookPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultNotebookPreferenceStore
    entries: dict[str, DefaultNotebookPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultNotebookPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultNotebookPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultNotebookPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultNotebookPreference]:
        return self.inner.list()


def new_cached_default_notebook_preference_store(
    inner: MemoryDefaultNotebookPreferenceStore,
    ttl: int,
    clock: Clock,
) -> DefaultNotebookPreferenceStore:
    return CachedDefaultNotebookPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultNotebookPreferenceQuery:
    """Selects default notebook preferences. Empty fields match all."""

    segment: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultNotebookPreference) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultNotebookPreference]) -> list[DefaultNotebookPreference]:
        matched: list[DefaultNotebookPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_notebook_preferences(
    store: DefaultNotebookPreferenceStore,
    query: DefaultNotebookPreferenceQuery,
) -> list[DefaultNotebookPreference]:
    return query.apply(store.list())


@dataclass
class DefaultNotebookPreferenceView:
    """How screens and exports show a default notebook preference."""

    code: str
    title: str
    window_days: str
    grace_days: str
    threshold_text: str
    archived: str
    row_count: str
    segment_text: str
    null_ratio: str
    sample_rate: str
    margin_text: str
    status_label: str


def to_default_notebook_preference_view(item: DefaultNotebookPreference) -> DefaultNotebookPreferenceView:
    return DefaultNotebookPreferenceView(
        code=item.code,
        title=item.title,
        window_days=str(item.window_days),
        grace_days=str(item.grace_days),
        threshold_text=format(item.threshold, ".2f"),
        archived=f"{item.archived}",
        row_count=str(item.row_count),
        segment_text=truncate(item.segment, 120),
        null_ratio=format(item.null_ratio, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        margin_text=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_default_notebook_preference_views(
    items: list[DefaultNotebookPreference],
) -> list[DefaultNotebookPreferenceView]:
    views: list[DefaultNotebookPreferenceView] = []
    for item in items:
        views.append(to_default_notebook_preference_view(item))
    return views


def sum_default_notebook_preference_view(view: DefaultNotebookPreferenceView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_grace_days = int(view.grace_days)
    parsed_threshold = float(view.threshold_text)
    return float(parsed_window_days) + float(parsed_grace_days) + parsed_threshold


@dataclass
class DefaultNotebookPreferenceManager:
    """Moves default notebook preferences through their life cycle and keeps a journal of what it did."""

    store: DefaultNotebookPreferenceStore
    validator: DefaultNotebookPreferenceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default notebook preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultNotebookPreferenceStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default notebook preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultNotebookPreferenceStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_default_notebook_preference_manager(
    store: DefaultNotebookPreferenceStore,
    clock: Clock,
) -> DefaultNotebookPreferenceManager:
    return DefaultNotebookPreferenceManager(
        store=store,
        validator=default_default_notebook_preference_validator(),
        clock=clock,
        journal=[],
    )


def default_notebook_preference_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_default_notebook_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_default_notebook_preference_code(code: str) -> str:
    """Puts a default notebook preference code in its canonical DNP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DNP-"):
        return clean
    return f"DNP-{clean.replace(' ', '-')}"
