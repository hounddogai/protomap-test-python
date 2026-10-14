"""Legacy budget entries: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyBudgetEntryStatus(StrEnum):
    """Where a legacy budget entry is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LegacyBudgetEntry:
    """One legacy budget entry, with what the planners need to act on it."""

    code: str
    label: str
    created_at: int
    weight: float
    locale: str
    approved: bool
    floor_value: float
    external_ref: str
    threshold: float
    status: LegacyBudgetEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyBudgetEntryStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LegacyBudgetEntryStatus) -> bool:
        match self.status:
            case LegacyBudgetEntryStatus.IDLE:
                return next_ == LegacyBudgetEntryStatus.READY
            case LegacyBudgetEntryStatus.WARMING:
                return next_ == LegacyBudgetEntryStatus.READY or next_ == LegacyBudgetEntryStatus.STOPPED
            case LegacyBudgetEntryStatus.READY:
                match next_:
                    case LegacyBudgetEntryStatus.STOPPED:
                        return True
                return False
            case LegacyBudgetEntryStatus.DRAINING:
                match next_:
                    case LegacyBudgetEntryStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyBudgetEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy budget entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_value(self) -> float:
        return round(self.floor_value - self.threshold, 2)

    def copy(self) -> LegacyBudgetEntry:
        return LegacyBudgetEntry(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            weight=self.weight,
            locale=self.locale,
            approved=self.approved,
            floor_value=self.floor_value,
            external_ref=self.external_ref,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_legacy_budget_entry(code: str, label: str) -> LegacyBudgetEntry:
    """Starts a legacy budget entry in status idle."""
    return LegacyBudgetEntry(
        code=code,
        label=label,
        created_at=0,
        weight=0.0,
        locale="",
        approved=False,
        floor_value=0.0,
        external_ref="",
        threshold=0.0,
        status=LegacyBudgetEntryStatus.IDLE,
    )


class LegacyBudgetEntryRule(Protocol):
    """A rule a legacy budget entry must pass. Check returns its problems, or none."""

    def check(self, item: LegacyBudgetEntry) -> list[str]: ...


@dataclass
class LegacyBudgetEntryLocaleLengthRule:
    max_length: int

    def check(self, item: LegacyBudgetEntry) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyBudgetEntryLabelLengthRule:
    max_length: int

    def check(self, item: LegacyBudgetEntry) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyBudgetEntryExternalRefLengthRule:
    max_length: int

    def check(self, item: LegacyBudgetEntry) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyBudgetEntryRequiredLocaleRule:
    message: str

    def check(self, item: LegacyBudgetEntry) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyBudgetEntryRequiredExternalRefRule:
    message: str

    def check(self, item: LegacyBudgetEntry) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyBudgetEntryValidator:
    """Runs every rule of a legacy budget entry."""

    rules: list[LegacyBudgetEntryRule]

    def validate(self, item: LegacyBudgetEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyBudgetEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyBudgetEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_budget_entry_validator() -> LegacyBudgetEntryValidator:
    return LegacyBudgetEntryValidator(
        rules=[LegacyBudgetEntryLocaleLengthRule(max_length=3600), LegacyBudgetEntryLabelLengthRule(max_length=3600), LegacyBudgetEntryExternalRefLengthRule(max_length=80), LegacyBudgetEntryRequiredLocaleRule(message="legacy budget entry needs an entry"), LegacyBudgetEntryRequiredExternalRefRule(message="legacy budget entry needs an entry")],
    )


class LegacyBudgetEntryStore(Protocol):
    """Keeps legacy budget entries by code."""

    def find(self, code: str) -> LegacyBudgetEntry | None: ...

    def save(self, item: LegacyBudgetEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyBudgetEntry]: ...


@dataclass
class MemoryLegacyBudgetEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyBudgetEntry]
    order: list[str]

    def find(self, code: str) -> LegacyBudgetEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyBudgetEntry) -> None:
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

    def list(self) -> list[LegacyBudgetEntry]:
        out: list[LegacyBudgetEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_budget_entry_store() -> LegacyBudgetEntryStore:
    return MemoryLegacyBudgetEntryStore(items={}, order=[])


@dataclass
class CachedLegacyBudgetEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyBudgetEntryStore
    entries: dict[str, LegacyBudgetEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyBudgetEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyBudgetEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyBudgetEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyBudgetEntry]:
        return self.inner.list()


def new_cached_legacy_budget_entry_store(
    inner: MemoryLegacyBudgetEntryStore,
    ttl: int,
    clock: Clock,
) -> LegacyBudgetEntryStore:
    return CachedLegacyBudgetEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class LegacyBudgetEntryQuery:
    """Selects legacy budget entries. Empty fields match all."""

    locale: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyBudgetEntry) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyBudgetEntry]) -> list[LegacyBudgetEntry]:
        matched: list[LegacyBudgetEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_budget_entries(
    store: LegacyBudgetEntryStore,
    query: LegacyBudgetEntryQuery,
) -> list[LegacyBudgetEntry]:
    return query.apply(store.list())


@dataclass
class LegacyBudgetEntryView:
    """How screens and exports show a legacy budget entry."""

    code_text: str
    label_text: str
    created_at: str
    weight: str
    locale: str
    approved: str
    floor_value: str
    external_ref_text: str
    threshold: str
    status_label: str


def to_legacy_budget_entry_view(item: LegacyBudgetEntry) -> LegacyBudgetEntryView:
    return LegacyBudgetEntryView(
        code_text=truncate(item.code, 120),
        label_text=item.label,
        created_at=str(item.created_at),
        weight=format(item.weight, ".2f"),
        locale=item.locale,
        approved=f"{item.approved}",
        floor_value=format(item.floor_value, ".2f"),
        external_ref_text=item.external_ref,
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_budget_entry_views(items: list[LegacyBudgetEntry]) -> list[LegacyBudgetEntryView]:
    views: list[LegacyBudgetEntryView] = []
    for item in items:
        views.append(to_legacy_budget_entry_view(item))
    return views


def sum_legacy_budget_entry_view(view: LegacyBudgetEntryView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_weight = float(view.weight)
    parsed_floor_value = float(view.floor_value)
    return float(parsed_created_at) + parsed_weight + parsed_floor_value


@dataclass
class LegacyBudgetEntryReport:
    """Totals of legacy budget entries by locale."""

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


def build_legacy_budget_entry_report(
    title: str,
    items: list[LegacyBudgetEntry],
    clock: Clock,
) -> LegacyBudgetEntryReport:
    groups: dict[str, list[LegacyBudgetEntry]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyBudgetEntry] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return LegacyBudgetEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_budget_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 87380.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 87380.0:
            break
        spent += amount
        accepted += 1
    return accepted


def legacy_budget_entry_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
