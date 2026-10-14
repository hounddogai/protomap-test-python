"""Retention preferences: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RetentionPreferenceStatus(StrEnum):
    """Where a retention preference is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RetentionPreference:
    """A retention preference as the retention team keeps it."""

    code: str
    label: str
    ceiling: float
    discount: float
    locale: str
    watermark: int
    margin: float
    weight: float
    minimum: float
    region: str
    updated_at: int
    status: RetentionPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionPreferenceStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RetentionPreferenceStatus) -> bool:
        match self.status:
            case RetentionPreferenceStatus.PLANNED:
                match next_:
                    case RetentionPreferenceStatus.SCHEDULED | RetentionPreferenceStatus.IN_PROGRESS:
                        return True
                return False
            case RetentionPreferenceStatus.SCHEDULED:
                return next_ == RetentionPreferenceStatus.COMPLETED or next_ == RetentionPreferenceStatus.CANCELLED
            case RetentionPreferenceStatus.IN_PROGRESS:
                match next_:
                    case RetentionPreferenceStatus.COMPLETED | RetentionPreferenceStatus.CANCELLED:
                        return True
                return False
            case RetentionPreferenceStatus.COMPLETED:
                match next_:
                    case RetentionPreferenceStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RetentionPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'retention preference'} {self.code}"

    def net_load(self) -> float:
        return round(self.weight - float(self.updated_at), 2)

    def copy(self) -> RetentionPreference:
        return RetentionPreference(
            code=self.code,
            label=self.label,
            ceiling=self.ceiling,
            discount=self.discount,
            locale=self.locale,
            watermark=self.watermark,
            margin=self.margin,
            weight=self.weight,
            minimum=self.minimum,
            region=self.region,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_retention_preference(code: str, label: str) -> RetentionPreference:
    """Starts a retention preference in status planned."""
    return RetentionPreference(
        code=code,
        label=label,
        ceiling=0.0,
        discount=0.0,
        locale="",
        watermark=0,
        margin=0.0,
        weight=0.0,
        minimum=0.0,
        region="",
        updated_at=0,
        status=RetentionPreferenceStatus.PLANNED,
    )


class RetentionPreferenceRule(Protocol):
    """A rule a retention preference must pass. Check returns its problems, or none."""

    def check(self, item: RetentionPreference) -> list[str]: ...


@dataclass
class RetentionPreferenceRequiredCodeRule:
    message: str

    def check(self, item: RetentionPreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionPreferenceAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RetentionPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class RetentionPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: RetentionPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionPreferenceLocaleLengthRule:
    max_length: int

    def check(self, item: RetentionPreference) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionPreferenceRegionLengthRule:
    max_length: int

    def check(self, item: RetentionPreference) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionPreferenceRequiredLocaleRule:
    message: str

    def check(self, item: RetentionPreference) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionPreferenceValidator:
    """Runs every rule of a retention preference."""

    rules: list[RetentionPreferenceRule]

    def validate(self, item: RetentionPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RetentionPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RetentionPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_retention_preference_validator() -> RetentionPreferenceValidator:
    return RetentionPreferenceValidator(
        rules=[RetentionPreferenceRequiredCodeRule(message="retention preference needs this field"), RetentionPreferenceAllowedCodeRule(allowed=["rolling", "batched"]), RetentionPreferenceCodeLengthRule(max_length=86400), RetentionPreferenceLocaleLengthRule(max_length=3600), RetentionPreferenceRegionLengthRule(max_length=16), RetentionPreferenceRequiredLocaleRule(message="retention preference needs an entry")],
    )


class RetentionPreferenceStore(Protocol):
    """Keeps retention preferences by code."""

    def find(self, code: str) -> RetentionPreference | None: ...

    def save(self, item: RetentionPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RetentionPreference]: ...


@dataclass
class MemoryRetentionPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RetentionPreference]
    order: list[str]

    def find(self, code: str) -> RetentionPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RetentionPreference) -> None:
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

    def list(self) -> list[RetentionPreference]:
        out: list[RetentionPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_retention_preference_store() -> RetentionPreferenceStore:
    return MemoryRetentionPreferenceStore(items={}, order=[])


@dataclass
class CachedRetentionPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRetentionPreferenceStore
    entries: dict[str, RetentionPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RetentionPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RetentionPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RetentionPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RetentionPreference]:
        return self.inner.list()


def new_cached_retention_preference_store(
    inner: MemoryRetentionPreferenceStore,
    ttl: int,
    clock: Clock,
) -> RetentionPreferenceStore:
    return CachedRetentionPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RetentionPreferenceQuery:
    """Selects retention preferences. Empty fields match all."""

    locale: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: RetentionPreference) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RetentionPreference]) -> list[RetentionPreference]:
        matched: list[RetentionPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_retention_preferences(
    store: RetentionPreferenceStore,
    query: RetentionPreferenceQuery,
) -> list[RetentionPreference]:
    return query.apply(store.list())


@dataclass
class RetentionPreferenceView:
    """How screens and exports show a retention preference."""

    code_text: str
    label: str
    ceiling: str
    discount_text: str
    locale: str
    watermark_text: str
    margin: str
    weight: str
    minimum: str
    region_text: str
    updated_at: str
    status_label: str


def to_retention_preference_view(item: RetentionPreference) -> RetentionPreferenceView:
    return RetentionPreferenceView(
        code_text=truncate(item.code, 64),
        label=truncate(item.label, 64),
        ceiling=format(item.ceiling, ".2f"),
        discount_text=format(item.discount, ".2f"),
        locale=item.locale,
        watermark_text=str(item.watermark),
        margin=format(item.margin, ".2f"),
        weight=format(item.weight, ".2f"),
        minimum=format(item.minimum, ".2f"),
        region_text=item.region,
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_retention_preference_views(items: list[RetentionPreference]) -> list[RetentionPreferenceView]:
    views: list[RetentionPreferenceView] = []
    for item in items:
        views.append(to_retention_preference_view(item))
    return views


def sum_retention_preference_view(view: RetentionPreferenceView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_discount = float(view.discount_text)
    parsed_watermark = int(view.watermark_text)
    return parsed_ceiling + parsed_discount + float(parsed_watermark)


@dataclass
class RetentionPreferenceReport:
    """Totals of retention preferences by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_retention_preference_report(
    title: str,
    items: list[RetentionPreference],
    clock: Clock,
) -> RetentionPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return RetentionPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def retention_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 95461.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 95461.0:
            break
        spent += amount
        accepted += 1
    return accepted


def retention_preference_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_retention_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
