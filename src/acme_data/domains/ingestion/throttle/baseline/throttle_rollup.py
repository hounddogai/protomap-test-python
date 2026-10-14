"""Throttle rollups: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ThrottleRollupStatus(StrEnum):
    """Where a throttle rollup is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ThrottleRollup:
    """One throttle rollup, with what the planners need to act on it."""

    code: str
    label: str
    approved: bool
    minimum: float
    ceiling: float
    row_count: int
    starts_at: int
    contact_email: str
    phone: str
    status: ThrottleRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleRollupStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ThrottleRollupStatus) -> bool:
        match self.status:
            case ThrottleRollupStatus.PROPOSED:
                return next_ == ThrottleRollupStatus.APPROVED or next_ == ThrottleRollupStatus.REJECTED
            case ThrottleRollupStatus.APPROVED:
                return next_ == ThrottleRollupStatus.WITHDRAWN
            case ThrottleRollupStatus.REJECTED:
                return next_ == ThrottleRollupStatus.WITHDRAWN
        return False

    def move_to(self, next_: ThrottleRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_load(self) -> float:
        return round(float(self.row_count) * float(self.starts_at), 2)

    def copy(self) -> ThrottleRollup:
        return ThrottleRollup(
            code=self.code,
            label=self.label,
            approved=self.approved,
            minimum=self.minimum,
            ceiling=self.ceiling,
            row_count=self.row_count,
            starts_at=self.starts_at,
            contact_email=self.contact_email,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_throttle_rollup(code: str, label: str) -> ThrottleRollup:
    """Starts a throttle rollup in status proposed."""
    return ThrottleRollup(
        code=code,
        label=label,
        approved=False,
        minimum=0.0,
        ceiling=0.0,
        row_count=0,
        starts_at=0,
        contact_email="",
        phone="",
        status=ThrottleRollupStatus.PROPOSED,
    )


class ThrottleRollupRule(Protocol):
    """A rule a throttle rollup must pass. Check returns its problems, or none."""

    def check(self, item: ThrottleRollup) -> list[str]: ...


@dataclass
class ThrottleRollupRowCountRangeRule:
    min: int
    max: int

    def check(self, item: ThrottleRollup) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ThrottleRollupCodePrefixRule:
    prefix: str

    def check(self, item: ThrottleRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ThrottleRollupStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: ThrottleRollup) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ThrottleRollupApprovedGuardRule:
    limit: float

    def check(self, item: ThrottleRollup) -> list[str]:
        if item.approved and item.minimum > self.limit:
            return [f"minimum {item.minimum} exceeds {self.limit} while approved"]
        return []


@dataclass
class ThrottleRollupValidator:
    """Runs every rule of a throttle rollup."""

    rules: list[ThrottleRollupRule]

    def validate(self, item: ThrottleRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ThrottleRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottleRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_rollup_validator() -> ThrottleRollupValidator:
    return ThrottleRollupValidator(
        rules=[ThrottleRollupRowCountRangeRule(min=80, max=120), ThrottleRollupCodePrefixRule(prefix="REF"), ThrottleRollupStartsAtRangeRule(min=32, max=80), ThrottleRollupApprovedGuardRule(limit=7.3)],
    )


class ThrottleRollupStore(Protocol):
    """Keeps throttle rollups by code."""

    def find(self, code: str) -> ThrottleRollup | None: ...

    def save(self, item: ThrottleRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ThrottleRollup]: ...


@dataclass
class MemoryThrottleRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ThrottleRollup]
    order: list[str]

    def find(self, code: str) -> ThrottleRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ThrottleRollup) -> None:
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

    def list(self) -> list[ThrottleRollup]:
        out: list[ThrottleRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_throttle_rollup_store() -> ThrottleRollupStore:
    return MemoryThrottleRollupStore(items={}, order=[])


@dataclass
class CachedThrottleRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryThrottleRollupStore
    entries: dict[str, ThrottleRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ThrottleRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ThrottleRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ThrottleRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ThrottleRollup]:
        return self.inner.list()


def new_cached_throttle_rollup_store(
    inner: MemoryThrottleRollupStore,
    ttl: int,
    clock: Clock,
) -> ThrottleRollupStore:
    return CachedThrottleRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ThrottleRollupQuery:
    """Selects throttle rollups. Empty fields match all."""

    label: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ThrottleRollup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ThrottleRollup]) -> list[ThrottleRollup]:
        matched: list[ThrottleRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_throttle_rollups(store: ThrottleRollupStore, query: ThrottleRollupQuery) -> list[ThrottleRollup]:
    return query.apply(store.list())


@dataclass
class ThrottleRollupReport:
    """Totals of throttle rollups by label."""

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


def build_throttle_rollup_report(title: str, items: list[ThrottleRollup], clock: Clock) -> ThrottleRollupReport:
    groups: dict[str, list[ThrottleRollup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ThrottleRollup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return ThrottleRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def throttle_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 61140.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 61140.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_throttle_rollup(score: float) -> str:
    """Names the band a throttle rollup score falls in."""
    if score < 83.2:
        return "medium"
    if score < 85.2:
        return "ok"
    return "elevated"


def normalize_throttle_rollup_code(code: str) -> str:
    """Puts a throttle rollup code in its canonical TR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TR-"):
        return clean
    return f"TR-{clean.replace(' ', '-')}"
