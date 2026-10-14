"""Lenient classification profiles: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientClassificationProfileStatus(StrEnum):
    """Where a lenient classification profile is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LenientClassificationProfile:
    """A lenient classification profile as the classification team keeps it."""

    code: str
    title: str
    expires_at: int
    row_count: int
    dataset_id: str
    created_at: int
    status: LenientClassificationProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientClassificationProfileStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LenientClassificationProfileStatus) -> bool:
        match self.status:
            case LenientClassificationProfileStatus.NEW:
                return next_ == LenientClassificationProfileStatus.QUEUED or next_ == LenientClassificationProfileStatus.DONE
            case LenientClassificationProfileStatus.QUEUED:
                return next_ == LenientClassificationProfileStatus.RUNNING
            case LenientClassificationProfileStatus.RUNNING:
                return next_ == LenientClassificationProfileStatus.FAILED
            case LenientClassificationProfileStatus.DONE:
                return next_ == LenientClassificationProfileStatus.FAILED
        return False

    def move_to(self, next_: LenientClassificationProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient classification profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_exposure(self) -> float:
        return round(float(self.created_at) + float(self.row_count), 2)

    def copy(self) -> LenientClassificationProfile:
        return LenientClassificationProfile(
            code=self.code,
            title=self.title,
            expires_at=self.expires_at,
            row_count=self.row_count,
            dataset_id=self.dataset_id,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_lenient_classification_profile(code: str, title: str) -> LenientClassificationProfile:
    """Starts a lenient classification profile in status new."""
    return LenientClassificationProfile(
        code=code,
        title=title,
        expires_at=0,
        row_count=0,
        dataset_id="",
        created_at=0,
        status=LenientClassificationProfileStatus.NEW,
    )


class LenientClassificationProfileRule(Protocol):
    """A rule a lenient classification profile must pass. Check returns its problems, or none."""

    def check(self, item: LenientClassificationProfile) -> list[str]: ...


@dataclass
class LenientClassificationProfileRowCountRangeRule:
    min: int
    max: int

    def check(self, item: LenientClassificationProfile) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class LenientClassificationProfileTitleLengthRule:
    max_length: int

    def check(self, item: LenientClassificationProfile) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientClassificationProfileRequiredTitleRule:
    message: str

    def check(self, item: LenientClassificationProfile) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientClassificationProfileValidator:
    """Runs every rule of a lenient classification profile."""

    rules: list[LenientClassificationProfileRule]

    def validate(self, item: LenientClassificationProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientClassificationProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientClassificationProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_classification_profile_validator() -> LenientClassificationProfileValidator:
    return LenientClassificationProfileValidator(
        rules=[LenientClassificationProfileRowCountRangeRule(min=16, max=1000), LenientClassificationProfileTitleLengthRule(max_length=255), LenientClassificationProfileRequiredTitleRule(message="lenient classification profile needs this field")],
    )


class LenientClassificationProfileStore(Protocol):
    """Keeps lenient classification profiles by code."""

    def find(self, code: str) -> LenientClassificationProfile | None: ...

    def save(self, item: LenientClassificationProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientClassificationProfile]: ...


@dataclass
class MemoryLenientClassificationProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientClassificationProfile]
    order: list[str]

    def find(self, code: str) -> LenientClassificationProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientClassificationProfile) -> None:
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

    def list(self) -> list[LenientClassificationProfile]:
        out: list[LenientClassificationProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_classification_profile_store() -> LenientClassificationProfileStore:
    return MemoryLenientClassificationProfileStore(items={}, order=[])


@dataclass
class CachedLenientClassificationProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientClassificationProfileStore
    entries: dict[str, LenientClassificationProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientClassificationProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientClassificationProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientClassificationProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientClassificationProfile]:
        return self.inner.list()


def new_cached_lenient_classification_profile_store(
    inner: MemoryLenientClassificationProfileStore,
    ttl: int,
    clock: Clock,
) -> LenientClassificationProfileStore:
    return CachedLenientClassificationProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientClassificationProfileQuery:
    """Selects lenient classification profiles. Empty fields match all."""

    title: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientClassificationProfile) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientClassificationProfile]) -> list[LenientClassificationProfile]:
        matched: list[LenientClassificationProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_classification_profiles(
    store: LenientClassificationProfileStore,
    query: LenientClassificationProfileQuery,
) -> list[LenientClassificationProfile]:
    return query.apply(store.list())


@dataclass
class LenientClassificationProfileView:
    """How screens and exports show a lenient classification profile."""

    code: str
    title: str
    expires_at: str
    row_count: str
    dataset_id: str
    created_at: str
    status_label: str


def to_lenient_classification_profile_view(item: LenientClassificationProfile) -> LenientClassificationProfileView:
    return LenientClassificationProfileView(
        code=item.code,
        title=truncate(item.title, 64),
        expires_at=str(item.expires_at),
        row_count=str(item.row_count),
        dataset_id=item.dataset_id,
        created_at=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_classification_profile_views(
    items: list[LenientClassificationProfile],
) -> list[LenientClassificationProfileView]:
    views: list[LenientClassificationProfileView] = []
    for item in items:
        views.append(to_lenient_classification_profile_view(item))
    return views


def sum_lenient_classification_profile_view(view: LenientClassificationProfileView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_row_count = int(view.row_count)
    parsed_created_at = int(view.created_at)
    return float(parsed_expires_at) + float(parsed_row_count) + float(parsed_created_at)


@dataclass
class LenientClassificationProfileReport:
    """Totals of lenient classification profiles by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_lenient_classification_profile_report(
    title: str,
    items: list[LenientClassificationProfile],
    clock: Clock,
) -> LenientClassificationProfileReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return LenientClassificationProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_lenient_classification_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_classification_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 70873.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 70873.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_lenient_classification_profile_code(code: str) -> str:
    """Puts a lenient classification profile code in its canonical LCP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LCP-"):
        return clean
    return f"LCP-{clean.replace(' ', '-')}"
