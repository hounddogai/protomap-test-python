"""Primary retention tiers: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryRetentionTierStatus(StrEnum):
    """Where a primary retention tier is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PrimaryRetentionTier:
    """A primary retention tier as the retention team keeps it."""

    code: str
    label: str
    channel: str
    row_count: int
    column: str
    attempts: int
    threshold: float
    external_ref: str
    ends_at: int
    unit: str
    category: str
    status: PrimaryRetentionTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryRetentionTierStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PrimaryRetentionTierStatus) -> bool:
        match self.status:
            case PrimaryRetentionTierStatus.PROPOSED:
                match next_:
                    case PrimaryRetentionTierStatus.REJECTED:
                        return True
                return False
            case PrimaryRetentionTierStatus.APPROVED:
                return next_ == PrimaryRetentionTierStatus.REJECTED
            case PrimaryRetentionTierStatus.REJECTED:
                return next_ == PrimaryRetentionTierStatus.WITHDRAWN
        return False

    def move_to(self, next_: PrimaryRetentionTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary retention tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_value(self) -> float:
        return round(float(self.row_count) + float(self.ends_at), 2)

    def copy(self) -> PrimaryRetentionTier:
        return PrimaryRetentionTier(
            code=self.code,
            label=self.label,
            channel=self.channel,
            row_count=self.row_count,
            column=self.column,
            attempts=self.attempts,
            threshold=self.threshold,
            external_ref=self.external_ref,
            ends_at=self.ends_at,
            unit=self.unit,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_primary_retention_tier(code: str, label: str) -> PrimaryRetentionTier:
    """Starts a primary retention tier in status proposed."""
    return PrimaryRetentionTier(
        code=code,
        label=label,
        channel="",
        row_count=0,
        column="",
        attempts=0,
        threshold=0.0,
        external_ref="",
        ends_at=0,
        unit="",
        category="",
        status=PrimaryRetentionTierStatus.PROPOSED,
    )


class PrimaryRetentionTierRule(Protocol):
    """A rule a primary retention tier must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryRetentionTier) -> list[str]: ...


@dataclass
class PrimaryRetentionTierColumnLengthRule:
    max_length: int

    def check(self, item: PrimaryRetentionTier) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryRetentionTierRowCountRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryRetentionTier) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryRetentionTierRequiredLabelRule:
    message: str

    def check(self, item: PrimaryRetentionTier) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryRetentionTierValidator:
    """Runs every rule of a primary retention tier."""

    rules: list[PrimaryRetentionTierRule]

    def validate(self, item: PrimaryRetentionTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryRetentionTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryRetentionTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_retention_tier_validator() -> PrimaryRetentionTierValidator:
    return PrimaryRetentionTierValidator(
        rules=[PrimaryRetentionTierColumnLengthRule(max_length=16), PrimaryRetentionTierRowCountRangeRule(min=16, max=120), PrimaryRetentionTierRequiredLabelRule(message="primary retention tier needs a value")],
    )


class PrimaryRetentionTierStore(Protocol):
    """Keeps primary retention tiers by code."""

    def find(self, code: str) -> PrimaryRetentionTier | None: ...

    def save(self, item: PrimaryRetentionTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryRetentionTier]: ...


@dataclass
class MemoryPrimaryRetentionTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryRetentionTier]
    order: list[str]

    def find(self, code: str) -> PrimaryRetentionTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryRetentionTier) -> None:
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

    def list(self) -> list[PrimaryRetentionTier]:
        out: list[PrimaryRetentionTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_retention_tier_store() -> PrimaryRetentionTierStore:
    return MemoryPrimaryRetentionTierStore(items={}, order=[])


@dataclass
class CachedPrimaryRetentionTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryRetentionTierStore
    entries: dict[str, PrimaryRetentionTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryRetentionTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryRetentionTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryRetentionTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryRetentionTier]:
        return self.inner.list()


def new_cached_primary_retention_tier_store(
    inner: MemoryPrimaryRetentionTierStore,
    ttl: int,
    clock: Clock,
) -> PrimaryRetentionTierStore:
    return CachedPrimaryRetentionTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryRetentionTierQuery:
    """Selects primary retention tiers. Empty fields match all."""

    channel: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryRetentionTier) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryRetentionTier]) -> list[PrimaryRetentionTier]:
        matched: list[PrimaryRetentionTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_retention_tiers(
    store: PrimaryRetentionTierStore,
    query: PrimaryRetentionTierQuery,
) -> list[PrimaryRetentionTier]:
    return query.apply(store.list())


@dataclass
class PrimaryRetentionTierView:
    """How screens and exports show a primary retention tier."""

    code: str
    label: str
    channel: str
    row_count: str
    column_text: str
    attempts: str
    threshold: str
    external_ref_text: str
    ends_at_text: str
    unit: str
    category: str
    status_label: str


def to_primary_retention_tier_view(item: PrimaryRetentionTier) -> PrimaryRetentionTierView:
    return PrimaryRetentionTierView(
        code=item.code,
        label=item.label,
        channel=truncate(item.channel, 80),
        row_count=str(item.row_count),
        column_text=item.column,
        attempts=str(item.attempts),
        threshold=format(item.threshold, ".2f"),
        external_ref_text=truncate(item.external_ref, 120),
        ends_at_text=str(item.ends_at),
        unit=item.unit,
        category=item.category,
        status_label=f"{item.status}".upper(),
    )


def to_primary_retention_tier_views(items: list[PrimaryRetentionTier]) -> list[PrimaryRetentionTierView]:
    views: list[PrimaryRetentionTierView] = []
    for item in items:
        views.append(to_primary_retention_tier_view(item))
    return views


def sum_primary_retention_tier_view(view: PrimaryRetentionTierView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_attempts = int(view.attempts)
    parsed_threshold = float(view.threshold)
    return float(parsed_row_count) + float(parsed_attempts) + parsed_threshold


@dataclass
class PrimaryRetentionTierReport:
    """Totals of primary retention tiers by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_primary_retention_tier_report(
    title: str,
    items: list[PrimaryRetentionTier],
    clock: Clock,
) -> PrimaryRetentionTierReport:
    groups: dict[str, list[PrimaryRetentionTier]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryRetentionTier] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return PrimaryRetentionTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryRetentionTierWorkflow:
    """Moves primary retention tiers through their life cycle and keeps a journal of what it did."""

    store: PrimaryRetentionTierStore
    validator: PrimaryRetentionTierValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary retention tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryRetentionTierStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary retention tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryRetentionTierStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_primary_retention_tier_workflow(
    store: PrimaryRetentionTierStore,
    clock: Clock,
) -> PrimaryRetentionTierWorkflow:
    return PrimaryRetentionTierWorkflow(
        store=store,
        validator=default_primary_retention_tier_validator(),
        clock=clock,
        journal=[],
    )


def normalize_primary_retention_tier_code(code: str) -> str:
    """Puts a primary retention tier code in its canonical PRT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PRT-"):
        return clean
    return f"PRT-{clean.replace(' ', '-')}"


def merge_primary_retention_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_retention_tier_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
