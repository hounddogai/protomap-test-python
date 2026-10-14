"""Lenient feature view entries: the record, its validation rules, stores, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.threshold.deployment_forecast import DeploymentForecast
from acme_data.domains.mlops.deployment.threshold.primary_deployment_ledger import (
    classify_primary_deployment_ledger,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientFeatureViewEntryStatus(StrEnum):
    """Where a lenient feature view entry is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LenientFeatureViewEntry:
    """The record of a lenient feature view entry and its current status."""

    code: str
    title: str
    feature_name: str
    created_at: int
    discount: float
    status: LenientFeatureViewEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientFeatureViewEntryStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LenientFeatureViewEntryStatus) -> bool:
        match self.status:
            case LenientFeatureViewEntryStatus.IDLE:
                return next_ == LenientFeatureViewEntryStatus.STOPPED
            case LenientFeatureViewEntryStatus.WARMING:
                match next_:
                    case LenientFeatureViewEntryStatus.STOPPED:
                        return True
                return False
            case LenientFeatureViewEntryStatus.READY:
                match next_:
                    case LenientFeatureViewEntryStatus.DRAINING | LenientFeatureViewEntryStatus.STOPPED:
                        return True
                return False
            case LenientFeatureViewEntryStatus.DRAINING:
                return next_ == LenientFeatureViewEntryStatus.STOPPED
        return False

    def move_to(self, next_: LenientFeatureViewEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient feature view entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_volume(self) -> float:
        return round(self.discount - float(self.created_at), 2)

    def copy(self) -> LenientFeatureViewEntry:
        return LenientFeatureViewEntry(
            code=self.code,
            title=self.title,
            feature_name=self.feature_name,
            created_at=self.created_at,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_lenient_feature_view_entry(code: str, title: str) -> LenientFeatureViewEntry:
    """Starts a lenient feature view entry in status idle."""
    return LenientFeatureViewEntry(
        code=code,
        title=title,
        feature_name="",
        created_at=0,
        discount=0.0,
        status=LenientFeatureViewEntryStatus.IDLE,
    )


class LenientFeatureViewEntryRule(Protocol):
    """A rule a lenient feature view entry must pass. Check returns its problems, or none."""

    def check(self, item: LenientFeatureViewEntry) -> list[str]: ...


@dataclass
class LenientFeatureViewEntryCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: LenientFeatureViewEntry) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class LenientFeatureViewEntryRequiredFeatureNameRule:
    message: str

    def check(self, item: LenientFeatureViewEntry) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientFeatureViewEntryDiscountRangeRule:
    min: float
    max: float

    def check(self, item: LenientFeatureViewEntry) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class LenientFeatureViewEntryRequiredTitleRule:
    message: str

    def check(self, item: LenientFeatureViewEntry) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientFeatureViewEntryValidator:
    """Runs every rule of a lenient feature view entry."""

    rules: list[LenientFeatureViewEntryRule]

    def validate(self, item: LenientFeatureViewEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientFeatureViewEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientFeatureViewEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_feature_view_entry_validator() -> LenientFeatureViewEntryValidator:
    return LenientFeatureViewEntryValidator(
        rules=[LenientFeatureViewEntryCreatedAtRangeRule(min=32, max=255), LenientFeatureViewEntryRequiredFeatureNameRule(message="lenient feature view entry needs a value"), LenientFeatureViewEntryDiscountRangeRule(min=2.2, max=4255.6), LenientFeatureViewEntryRequiredTitleRule(message="lenient feature view entry needs an entry")],
    )


class LenientFeatureViewEntryStore(Protocol):
    """Keeps lenient feature view entries by code."""

    def find(self, code: str) -> LenientFeatureViewEntry | None: ...

    def save(self, item: LenientFeatureViewEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientFeatureViewEntry]: ...


@dataclass
class MemoryLenientFeatureViewEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientFeatureViewEntry]
    order: list[str]

    def find(self, code: str) -> LenientFeatureViewEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientFeatureViewEntry) -> None:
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

    def list(self) -> list[LenientFeatureViewEntry]:
        out: list[LenientFeatureViewEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_feature_view_entry_store() -> LenientFeatureViewEntryStore:
    return MemoryLenientFeatureViewEntryStore(items={}, order=[])


@dataclass
class CachedLenientFeatureViewEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientFeatureViewEntryStore
    entries: dict[str, LenientFeatureViewEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientFeatureViewEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientFeatureViewEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientFeatureViewEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientFeatureViewEntry]:
        return self.inner.list()


def new_cached_lenient_feature_view_entry_store(
    inner: MemoryLenientFeatureViewEntryStore,
    ttl: int,
    clock: Clock,
) -> LenientFeatureViewEntryStore:
    return CachedLenientFeatureViewEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientFeatureViewEntryQuery:
    """Selects lenient feature view entries. Empty fields match all."""

    title: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientFeatureViewEntry) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientFeatureViewEntry]) -> list[LenientFeatureViewEntry]:
        matched: list[LenientFeatureViewEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_feature_view_entries(
    store: LenientFeatureViewEntryStore,
    query: LenientFeatureViewEntryQuery,
) -> list[LenientFeatureViewEntry]:
    return query.apply(store.list())


@dataclass
class LenientFeatureViewEntryView:
    """How screens and exports show a lenient feature view entry."""

    code_text: str
    title_text: str
    feature_name_text: str
    created_at: str
    discount_text: str
    status_label: str


def to_lenient_feature_view_entry_view(item: LenientFeatureViewEntry) -> LenientFeatureViewEntryView:
    return LenientFeatureViewEntryView(
        code_text=truncate(item.code, 40),
        title_text=item.title,
        feature_name_text=item.feature_name,
        created_at=str(item.created_at),
        discount_text=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_feature_view_entry_views(items: list[LenientFeatureViewEntry]) -> list[LenientFeatureViewEntryView]:
    views: list[LenientFeatureViewEntryView] = []
    for item in items:
        views.append(to_lenient_feature_view_entry_view(item))
    return views


def sum_lenient_feature_view_entry_view(view: LenientFeatureViewEntryView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_discount = float(view.discount_text)
    return float(parsed_created_at) + parsed_discount


@dataclass
class LenientFeatureViewEntryReport:
    """Totals of lenient feature view entries by title."""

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


def build_lenient_feature_view_entry_report(
    title: str,
    items: list[LenientFeatureViewEntry],
    clock: Clock,
) -> LenientFeatureViewEntryReport:
    groups: dict[str, list[LenientFeatureViewEntry]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientFeatureViewEntry] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return LenientFeatureViewEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_lenient_feature_view_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_feature_view_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.95
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def lenient_feature_view_entry_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_deployment_forecasts_for_entry(items: list[DeploymentForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_lenient_feature_view_entries_from_forecast(
    items: list[DeploymentForecast],
) -> list[LenientFeatureViewEntry]:
    out: list[LenientFeatureViewEntry] = []
    for item in items:
        derived = new_lenient_feature_view_entry(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def rank_lenient_feature_view_entry(item: LenientFeatureViewEntry) -> str:
    return classify_primary_deployment_ledger(item.projected_volume())
