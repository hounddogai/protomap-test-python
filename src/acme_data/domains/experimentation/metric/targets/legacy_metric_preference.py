"""Legacy metric preferences: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class LegacyMetricPreferenceStatus(StrEnum):
    """Where a legacy metric preference is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyMetricPreference:
    """A legacy metric preference as the metric team keeps it."""

    code: str
    name: str
    attributes: dict[str, str]
    starts_at: int
    accuracy: float
    ends_at: int
    status: LegacyMetricPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyMetricPreferenceStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyMetricPreferenceStatus) -> bool:
        match self.status:
            case LegacyMetricPreferenceStatus.NEW:
                return next_ == LegacyMetricPreferenceStatus.QUEUED or next_ == LegacyMetricPreferenceStatus.DONE
            case LegacyMetricPreferenceStatus.QUEUED:
                match next_:
                    case LegacyMetricPreferenceStatus.DONE:
                        return True
                return False
            case LegacyMetricPreferenceStatus.RUNNING:
                match next_:
                    case LegacyMetricPreferenceStatus.DONE:
                        return True
                return False
            case LegacyMetricPreferenceStatus.DONE:
                return next_ == LegacyMetricPreferenceStatus.FAILED
        return False

    def move_to(self, next_: LegacyMetricPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy metric preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'legacy metric preference'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_total(self) -> float:
        return round(float(self.starts_at) - self.accuracy, 2)

    def copy(self) -> LegacyMetricPreference:
        return LegacyMetricPreference(
            code=self.code,
            name=self.name,
            attributes=self.attributes,
            starts_at=self.starts_at,
            accuracy=self.accuracy,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_metric_preference(code: str, name: str) -> LegacyMetricPreference:
    """Starts a legacy metric preference in status new."""
    return LegacyMetricPreference(
        code=code,
        name=name,
        attributes={},
        starts_at=0,
        accuracy=0.0,
        ends_at=0,
        status=LegacyMetricPreferenceStatus.NEW,
    )


class LegacyMetricPreferenceRule(Protocol):
    """A rule a legacy metric preference must pass. Check returns its problems, or none."""

    def check(self, item: LegacyMetricPreference) -> list[str]: ...


@dataclass
class LegacyMetricPreferenceStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: LegacyMetricPreference) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class LegacyMetricPreferenceNameLengthRule:
    max_length: int

    def check(self, item: LegacyMetricPreference) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyMetricPreferenceAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LegacyMetricPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class LegacyMetricPreferenceEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: LegacyMetricPreference) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class LegacyMetricPreferenceRequiredCodeRule:
    message: str

    def check(self, item: LegacyMetricPreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyMetricPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: LegacyMetricPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyMetricPreferenceValidator:
    """Runs every rule of a legacy metric preference."""

    rules: list[LegacyMetricPreferenceRule]

    def validate(self, item: LegacyMetricPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyMetricPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyMetricPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_metric_preference_validator() -> LegacyMetricPreferenceValidator:
    return LegacyMetricPreferenceValidator(
        rules=[LegacyMetricPreferenceStartsAtRangeRule(min=16, max=120), LegacyMetricPreferenceNameLengthRule(max_length=16), LegacyMetricPreferenceAllowedCodeRule(allowed=[]), LegacyMetricPreferenceEndsAtRangeRule(min=16, max=120), LegacyMetricPreferenceRequiredCodeRule(message="legacy metric preference needs a value"), LegacyMetricPreferenceCodeLengthRule(max_length=255)],
    )


class LegacyMetricPreferenceStore(Protocol):
    """Keeps legacy metric preferences by code."""

    def find(self, code: str) -> LegacyMetricPreference | None: ...

    def save(self, item: LegacyMetricPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyMetricPreference]: ...


@dataclass
class MemoryLegacyMetricPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyMetricPreference]
    order: list[str]

    def find(self, code: str) -> LegacyMetricPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyMetricPreference) -> None:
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

    def list(self) -> list[LegacyMetricPreference]:
        out: list[LegacyMetricPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_metric_preference_store() -> LegacyMetricPreferenceStore:
    return MemoryLegacyMetricPreferenceStore(items={}, order=[])


@dataclass
class CachedLegacyMetricPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyMetricPreferenceStore
    entries: dict[str, LegacyMetricPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyMetricPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyMetricPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyMetricPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyMetricPreference]:
        return self.inner.list()


def new_cached_legacy_metric_preference_store(
    inner: MemoryLegacyMetricPreferenceStore,
    ttl: int,
    clock: Clock,
) -> LegacyMetricPreferenceStore:
    return CachedLegacyMetricPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyMetricPreferenceQuery:
    """Selects legacy metric preferences. Empty fields match all."""

    name: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyMetricPreference) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyMetricPreference]) -> list[LegacyMetricPreference]:
        matched: list[LegacyMetricPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_metric_preferences(
    store: LegacyMetricPreferenceStore,
    query: LegacyMetricPreferenceQuery,
) -> list[LegacyMetricPreference]:
    return query.apply(store.list())


@dataclass
class LegacyMetricPreferenceView:
    """How screens and exports show a legacy metric preference."""

    code: str
    name: str
    starts_at_text: str
    accuracy: str
    ends_at: str
    status_label: str


def to_legacy_metric_preference_view(item: LegacyMetricPreference) -> LegacyMetricPreferenceView:
    return LegacyMetricPreferenceView(
        code=truncate(item.code, 120),
        name=truncate(item.name, 80),
        starts_at_text=str(item.starts_at),
        accuracy=format(item.accuracy, ".2f"),
        ends_at=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_metric_preference_views(items: list[LegacyMetricPreference]) -> list[LegacyMetricPreferenceView]:
    views: list[LegacyMetricPreferenceView] = []
    for item in items:
        views.append(to_legacy_metric_preference_view(item))
    return views


def sum_legacy_metric_preference_view(view: LegacyMetricPreferenceView) -> float:
    parsed_starts_at = int(view.starts_at_text)
    parsed_accuracy = float(view.accuracy)
    parsed_ends_at = int(view.ends_at)
    return float(parsed_starts_at) + parsed_accuracy + float(parsed_ends_at)


@dataclass
class LegacyMetricPreferenceManager:
    """Moves legacy metric preferences through their life cycle and keeps a journal of what it did."""

    store: LegacyMetricPreferenceStore
    validator: LegacyMetricPreferenceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy metric preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyMetricPreferenceStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy metric preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyMetricPreferenceStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_legacy_metric_preference_manager(
    store: LegacyMetricPreferenceStore,
    clock: Clock,
) -> LegacyMetricPreferenceManager:
    return LegacyMetricPreferenceManager(
        store=store,
        validator=default_legacy_metric_preference_validator(),
        clock=clock,
        journal=[],
    )


def legacy_metric_preference_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_legacy_metric_preference_code(code: str) -> str:
    """Puts a legacy metric preference code in its canonical LMP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LMP-"):
        return clean
    return f"LMP-{clean.replace(' ', '-')}"


def merge_legacy_metric_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_metric_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 66843.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 66843.0:
            break
        spent += amount
        accepted += 1
    return accepted
