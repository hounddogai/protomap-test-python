"""Strict classification preferences: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictClassificationPreferenceStatus(StrEnum):
    """Where a strict classification preference is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictClassificationPreference:
    """One strict classification preference, with what the planners need to act on it."""

    code: str
    label: str
    created_at: int
    description: str
    batch_size: int
    status: StrictClassificationPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictClassificationPreferenceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictClassificationPreferenceStatus) -> bool:
        match self.status:
            case StrictClassificationPreferenceStatus.OPEN:
                return next_ == StrictClassificationPreferenceStatus.RESOLVED
            case StrictClassificationPreferenceStatus.IN_REVIEW:
                match next_:
                    case StrictClassificationPreferenceStatus.ARCHIVED:
                        return True
                return False
            case StrictClassificationPreferenceStatus.RESOLVED:
                match next_:
                    case StrictClassificationPreferenceStatus.ARCHIVED:
                        return True
                return False
            case StrictClassificationPreferenceStatus.REOPENED:
                return next_ == StrictClassificationPreferenceStatus.ARCHIVED
        return False

    def move_to(self, next_: StrictClassificationPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict classification preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'strict classification preference'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.created_at) + float(self.batch_size), 2)

    def copy(self) -> StrictClassificationPreference:
        return StrictClassificationPreference(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            description=self.description,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_strict_classification_preference(code: str, label: str) -> StrictClassificationPreference:
    """Starts a strict classification preference in status open."""
    return StrictClassificationPreference(
        code=code,
        label=label,
        created_at=0,
        description="",
        batch_size=0,
        status=StrictClassificationPreferenceStatus.OPEN,
    )


class StrictClassificationPreferenceRule(Protocol):
    """A rule a strict classification preference must pass. Check returns its problems, or none."""

    def check(self, item: StrictClassificationPreference) -> list[str]: ...


@dataclass
class StrictClassificationPreferenceDescriptionLengthRule:
    max_length: int

    def check(self, item: StrictClassificationPreference) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictClassificationPreferenceBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: StrictClassificationPreference) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictClassificationPreferenceAllowedCodeRule:
    allowed: list[str]

    def check(self, item: StrictClassificationPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class StrictClassificationPreferenceRequiredDescriptionRule:
    message: str

    def check(self, item: StrictClassificationPreference) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictClassificationPreferenceLabelLengthRule:
    max_length: int

    def check(self, item: StrictClassificationPreference) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictClassificationPreferenceValidator:
    """Runs every rule of a strict classification preference."""

    rules: list[StrictClassificationPreferenceRule]

    def validate(self, item: StrictClassificationPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictClassificationPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictClassificationPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_classification_preference_validator() -> StrictClassificationPreferenceValidator:
    return StrictClassificationPreferenceValidator(
        rules=[StrictClassificationPreferenceDescriptionLengthRule(max_length=64), StrictClassificationPreferenceBatchSizeRangeRule(min=32, max=80), StrictClassificationPreferenceAllowedCodeRule(allowed=["seasonal", "capped", "rolling"]), StrictClassificationPreferenceRequiredDescriptionRule(message="strict classification preference needs a value"), StrictClassificationPreferenceLabelLengthRule(max_length=255)],
    )


class StrictClassificationPreferenceStore(Protocol):
    """Keeps strict classification preferences by code."""

    def find(self, code: str) -> StrictClassificationPreference | None: ...

    def save(self, item: StrictClassificationPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictClassificationPreference]: ...


@dataclass
class MemoryStrictClassificationPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictClassificationPreference]
    order: list[str]

    def find(self, code: str) -> StrictClassificationPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictClassificationPreference) -> None:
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

    def list(self) -> list[StrictClassificationPreference]:
        out: list[StrictClassificationPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_classification_preference_store() -> StrictClassificationPreferenceStore:
    return MemoryStrictClassificationPreferenceStore(items={}, order=[])


@dataclass
class CachedStrictClassificationPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictClassificationPreferenceStore
    entries: dict[str, StrictClassificationPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictClassificationPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictClassificationPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictClassificationPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictClassificationPreference]:
        return self.inner.list()


def new_cached_strict_classification_preference_store(
    inner: MemoryStrictClassificationPreferenceStore,
    ttl: int,
    clock: Clock,
) -> StrictClassificationPreferenceStore:
    return CachedStrictClassificationPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictClassificationPreferenceQuery:
    """Selects strict classification preferences. Empty fields match all."""

    label: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictClassificationPreference) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictClassificationPreference]) -> list[StrictClassificationPreference]:
        matched: list[StrictClassificationPreference] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_classification_preferences(
    store: StrictClassificationPreferenceStore,
    query: StrictClassificationPreferenceQuery,
) -> list[StrictClassificationPreference]:
    return query.apply(store.list())


@dataclass
class StrictClassificationPreferenceView:
    """How screens and exports show a strict classification preference."""

    code: str
    label: str
    created_at: str
    description: str
    batch_size: str
    status_label: str


def to_strict_classification_preference_view(
    item: StrictClassificationPreference,
) -> StrictClassificationPreferenceView:
    return StrictClassificationPreferenceView(
        code=item.code,
        label=item.label,
        created_at=str(item.created_at),
        description=item.description,
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_strict_classification_preference_views(
    items: list[StrictClassificationPreference],
) -> list[StrictClassificationPreferenceView]:
    views: list[StrictClassificationPreferenceView] = []
    for item in items:
        views.append(to_strict_classification_preference_view(item))
    return views


def sum_strict_classification_preference_view(view: StrictClassificationPreferenceView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_batch_size = int(view.batch_size)
    return float(parsed_created_at) + float(parsed_batch_size)


@dataclass
class StrictClassificationPreferenceReport:
    """Totals of strict classification preferences by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_strict_classification_preference_report(
    title: str,
    items: list[StrictClassificationPreference],
    clock: Clock,
) -> StrictClassificationPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return StrictClassificationPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_strict_classification_preference_code(code: str) -> str:
    """Puts a strict classification preference code in its canonical SCP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCP-"):
        return clean
    return f"SCP-{clean.replace(' ', '-')}"


def strict_classification_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def merge_strict_classification_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def strict_classification_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 24818.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 24818.0:
            break
        spent += amount
        accepted += 1
    return accepted
