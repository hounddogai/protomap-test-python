"""Steward cycles: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StewardCycleStatus(StrEnum):
    """Where a steward cycle is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StewardCycle:
    """A steward cycle. Its code is unique within a tenant."""

    code: str
    name: str
    schema_version: int
    segment: str
    label: str
    revision: int
    accuracy: float
    feature_name: str
    status: StewardCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardCycleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StewardCycleStatus) -> bool:
        match self.status:
            case StewardCycleStatus.OPEN:
                return next_ == StewardCycleStatus.REOPENED
            case StewardCycleStatus.IN_REVIEW:
                return next_ == StewardCycleStatus.REOPENED
            case StewardCycleStatus.RESOLVED:
                match next_:
                    case StewardCycleStatus.REOPENED:
                        return True
                return False
            case StewardCycleStatus.REOPENED:
                match next_:
                    case StewardCycleStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: StewardCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_volume(self) -> float:
        return round(self.accuracy * float(self.schema_version), 2)

    def copy(self) -> StewardCycle:
        return StewardCycle(
            code=self.code,
            name=self.name,
            schema_version=self.schema_version,
            segment=self.segment,
            label=self.label,
            revision=self.revision,
            accuracy=self.accuracy,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_steward_cycle(code: str, name: str) -> StewardCycle:
    """Starts a steward cycle in status open."""
    return StewardCycle(
        code=code,
        name=name,
        schema_version=0,
        segment="",
        label="",
        revision=0,
        accuracy=0.0,
        feature_name="",
        status=StewardCycleStatus.OPEN,
    )


class StewardCycleRule(Protocol):
    """A rule a steward cycle must pass. Check returns its problems, or none."""

    def check(self, item: StewardCycle) -> list[str]: ...


@dataclass
class StewardCycleAllowedNameRule:
    allowed: list[str]

    def check(self, item: StewardCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is stale"]
        return []


@dataclass
class StewardCycleRequiredLabelRule:
    message: str

    def check(self, item: StewardCycle) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardCycleCodeLengthRule:
    max_length: int

    def check(self, item: StewardCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardCycleValidator:
    """Runs every rule of a steward cycle."""

    rules: list[StewardCycleRule]

    def validate(self, item: StewardCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StewardCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_cycle_validator() -> StewardCycleValidator:
    return StewardCycleValidator(
        rules=[StewardCycleAllowedNameRule(allowed=[]), StewardCycleRequiredLabelRule(message="steward cycle needs a value"), StewardCycleCodeLengthRule(max_length=80)],
    )


class StewardCycleStore(Protocol):
    """Keeps steward cycles by code."""

    def find(self, code: str) -> StewardCycle | None: ...

    def save(self, item: StewardCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StewardCycle]: ...


@dataclass
class MemoryStewardCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StewardCycle]
    order: list[str]

    def find(self, code: str) -> StewardCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StewardCycle) -> None:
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

    def list(self) -> list[StewardCycle]:
        out: list[StewardCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_steward_cycle_store() -> StewardCycleStore:
    return MemoryStewardCycleStore(items={}, order=[])


@dataclass
class CachedStewardCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStewardCycleStore
    entries: dict[str, StewardCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StewardCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StewardCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StewardCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StewardCycle]:
        return self.inner.list()


def new_cached_steward_cycle_store(inner: MemoryStewardCycleStore, ttl: int, clock: Clock) -> StewardCycleStore:
    return CachedStewardCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StewardCycleQuery:
    """Selects steward cycles. Empty fields match all."""

    segment: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: StewardCycle) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StewardCycle]) -> list[StewardCycle]:
        matched: list[StewardCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_steward_cycles(store: StewardCycleStore, query: StewardCycleQuery) -> list[StewardCycle]:
    return query.apply(store.list())


@dataclass
class StewardCycleReport:
    """Totals of steward cycles by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_steward_cycle_report(title: str, items: list[StewardCycle], clock: Clock) -> StewardCycleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return StewardCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def steward_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 81810.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 81810.0:
            break
        spent += amount
        accepted += 1
    return accepted


def steward_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
