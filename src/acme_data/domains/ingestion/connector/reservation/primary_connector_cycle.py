"""Primary connector cycles: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryConnectorCycleStatus(StrEnum):
    """Where a primary connector cycle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PrimaryConnectorCycle:
    """A primary connector cycle. Its code is unique within a tenant."""

    code: str
    title: str
    rate: float
    weight: float
    revision: int
    score: float
    category: str
    starts_at: int
    sequence: int
    grace_days: int
    status: PrimaryConnectorCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryConnectorCycleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryConnectorCycleStatus) -> bool:
        match self.status:
            case PrimaryConnectorCycleStatus.REQUESTED:
                match next_:
                    case PrimaryConnectorCycleStatus.REVOKED:
                        return True
                return False
            case PrimaryConnectorCycleStatus.GRANTED:
                return next_ == PrimaryConnectorCycleStatus.REVOKED
            case PrimaryConnectorCycleStatus.REVOKED:
                match next_:
                    case PrimaryConnectorCycleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryConnectorCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary connector cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{'primary connector cycle'} {self.code}"

    def weighted_total(self) -> float:
        return round(self.weight - self.rate, 2)

    def copy(self) -> PrimaryConnectorCycle:
        return PrimaryConnectorCycle(
            code=self.code,
            title=self.title,
            rate=self.rate,
            weight=self.weight,
            revision=self.revision,
            score=self.score,
            category=self.category,
            starts_at=self.starts_at,
            sequence=self.sequence,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_primary_connector_cycle(code: str, title: str) -> PrimaryConnectorCycle:
    """Starts a primary connector cycle in status requested."""
    return PrimaryConnectorCycle(
        code=code,
        title=title,
        rate=0.0,
        weight=0.0,
        revision=0,
        score=0.0,
        category="",
        starts_at=0,
        sequence=0,
        grace_days=0,
        status=PrimaryConnectorCycleStatus.REQUESTED,
    )


class PrimaryConnectorCycleRule(Protocol):
    """A rule a primary connector cycle must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryConnectorCycle) -> list[str]: ...


@dataclass
class PrimaryConnectorCycleCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryConnectorCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryConnectorCycleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PrimaryConnectorCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class PrimaryConnectorCycleRateRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryConnectorCycle) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryConnectorCycleRequiredTitleRule:
    message: str

    def check(self, item: PrimaryConnectorCycle) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryConnectorCycleTitleLengthRule:
    max_length: int

    def check(self, item: PrimaryConnectorCycle) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryConnectorCycleRequiredCategoryRule:
    message: str

    def check(self, item: PrimaryConnectorCycle) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryConnectorCycleValidator:
    """Runs every rule of a primary connector cycle."""

    rules: list[PrimaryConnectorCycleRule]

    def validate(self, item: PrimaryConnectorCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryConnectorCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryConnectorCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_connector_cycle_validator() -> PrimaryConnectorCycleValidator:
    return PrimaryConnectorCycleValidator(
        rules=[PrimaryConnectorCycleCodePrefixRule(prefix="OPS"), PrimaryConnectorCycleAllowedCodeRule(allowed=["default"]), PrimaryConnectorCycleRateRangeRule(min=8.4, max=754.2), PrimaryConnectorCycleRequiredTitleRule(message="primary connector cycle needs an entry"), PrimaryConnectorCycleTitleLengthRule(max_length=120), PrimaryConnectorCycleRequiredCategoryRule(message="primary connector cycle needs an entry")],
    )


class PrimaryConnectorCycleStore(Protocol):
    """Keeps primary connector cycles by code."""

    def find(self, code: str) -> PrimaryConnectorCycle | None: ...

    def save(self, item: PrimaryConnectorCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryConnectorCycle]: ...


@dataclass
class MemoryPrimaryConnectorCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryConnectorCycle]
    order: list[str]

    def find(self, code: str) -> PrimaryConnectorCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryConnectorCycle) -> None:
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

    def list(self) -> list[PrimaryConnectorCycle]:
        out: list[PrimaryConnectorCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_connector_cycle_store() -> PrimaryConnectorCycleStore:
    return MemoryPrimaryConnectorCycleStore(items={}, order=[])


@dataclass
class CachedPrimaryConnectorCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryConnectorCycleStore
    entries: dict[str, PrimaryConnectorCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryConnectorCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryConnectorCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryConnectorCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryConnectorCycle]:
        return self.inner.list()


def new_cached_primary_connector_cycle_store(
    inner: MemoryPrimaryConnectorCycleStore,
    ttl: int,
    clock: Clock,
) -> PrimaryConnectorCycleStore:
    return CachedPrimaryConnectorCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryConnectorCycleQuery:
    """Selects primary connector cycles. Empty fields match all."""

    category: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryConnectorCycle) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryConnectorCycle]) -> list[PrimaryConnectorCycle]:
        matched: list[PrimaryConnectorCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_connector_cycles(
    store: PrimaryConnectorCycleStore,
    query: PrimaryConnectorCycleQuery,
) -> list[PrimaryConnectorCycle]:
    return query.apply(store.list())


@dataclass
class PrimaryConnectorCycleReport:
    """Totals of primary connector cycles by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_primary_connector_cycle_report(
    title: str,
    items: list[PrimaryConnectorCycle],
    clock: Clock,
) -> PrimaryConnectorCycleReport:
    groups: dict[str, list[PrimaryConnectorCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryConnectorCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return PrimaryConnectorCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_primary_connector_cycle(score: float) -> str:
    """Names the band a primary connector cycle score falls in."""
    if score < 21.3:
        return "high"
    if score < 26.8:
        return "critical"
    if score < 55.0:
        return "minimal"
    if score < 68.0:
        return "watch"
    return "low"


def merge_primary_connector_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
