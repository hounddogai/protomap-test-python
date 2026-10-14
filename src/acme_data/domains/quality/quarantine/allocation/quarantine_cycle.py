"""Quarantine cycles: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class QuarantineCycleStatus(StrEnum):
    """Where a quarantine cycle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class QuarantineCycle:
    """The record of a quarantine cycle and its current status."""

    code: str
    title: str
    name: str
    label: str
    approved: bool
    country: str
    score: float
    status: QuarantineCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineCycleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: QuarantineCycleStatus) -> bool:
        match self.status:
            case QuarantineCycleStatus.REQUESTED:
                match next_:
                    case QuarantineCycleStatus.GRANTED:
                        return True
                return False
            case QuarantineCycleStatus.GRANTED:
                return next_ == QuarantineCycleStatus.EXPIRED
            case QuarantineCycleStatus.REVOKED:
                return next_ == QuarantineCycleStatus.EXPIRED
        return False

    def move_to(self, next_: QuarantineCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'quarantine cycle'} {self.code}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> QuarantineCycle:
        return QuarantineCycle(
            code=self.code,
            title=self.title,
            name=self.name,
            label=self.label,
            approved=self.approved,
            country=self.country,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_quarantine_cycle(code: str, title: str) -> QuarantineCycle:
    """Starts a quarantine cycle in status requested."""
    return QuarantineCycle(
        code=code,
        title=title,
        name="",
        label="",
        approved=False,
        country="",
        score=0.0,
        status=QuarantineCycleStatus.REQUESTED,
    )


class QuarantineCycleRule(Protocol):
    """A rule a quarantine cycle must pass. Check returns its problems, or none."""

    def check(self, item: QuarantineCycle) -> list[str]: ...


@dataclass
class QuarantineCycleLabelLengthRule:
    max_length: int

    def check(self, item: QuarantineCycle) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineCycleRequiredTitleRule:
    message: str

    def check(self, item: QuarantineCycle) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineCycleRequiredCodeRule:
    message: str

    def check(self, item: QuarantineCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineCycleValidator:
    """Runs every rule of a quarantine cycle."""

    rules: list[QuarantineCycleRule]

    def validate(self, item: QuarantineCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QuarantineCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantineCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_cycle_validator() -> QuarantineCycleValidator:
    return QuarantineCycleValidator(
        rules=[QuarantineCycleLabelLengthRule(max_length=86400), QuarantineCycleRequiredTitleRule(message="quarantine cycle needs this field"), QuarantineCycleRequiredCodeRule(message="quarantine cycle needs an entry")],
    )


class QuarantineCycleStore(Protocol):
    """Keeps quarantine cycles by code."""

    def find(self, code: str) -> QuarantineCycle | None: ...

    def save(self, item: QuarantineCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QuarantineCycle]: ...


@dataclass
class MemoryQuarantineCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QuarantineCycle]
    order: list[str]

    def find(self, code: str) -> QuarantineCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QuarantineCycle) -> None:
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

    def list(self) -> list[QuarantineCycle]:
        out: list[QuarantineCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_quarantine_cycle_store() -> QuarantineCycleStore:
    return MemoryQuarantineCycleStore(items={}, order=[])


@dataclass
class CachedQuarantineCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQuarantineCycleStore
    entries: dict[str, QuarantineCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QuarantineCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QuarantineCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QuarantineCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QuarantineCycle]:
        return self.inner.list()


def new_cached_quarantine_cycle_store(
    inner: MemoryQuarantineCycleStore,
    ttl: int,
    clock: Clock,
) -> QuarantineCycleStore:
    return CachedQuarantineCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QuarantineCycleQuery:
    """Selects quarantine cycles. Empty fields match all."""

    country: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: QuarantineCycle) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QuarantineCycle]) -> list[QuarantineCycle]:
        matched: list[QuarantineCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_quarantine_cycles(store: QuarantineCycleStore, query: QuarantineCycleQuery) -> list[QuarantineCycle]:
    return query.apply(store.list())


@dataclass
class QuarantineCycleView:
    """How screens and exports show a quarantine cycle."""

    code_text: str
    title: str
    name_text: str
    label: str
    approved: str
    country: str
    score: str
    status_label: str


def to_quarantine_cycle_view(item: QuarantineCycle) -> QuarantineCycleView:
    return QuarantineCycleView(
        code_text=truncate(item.code, 120),
        title=item.title,
        name_text=truncate(item.name, 64),
        label=truncate(item.label, 64),
        approved=f"{item.approved}",
        country=truncate(item.country, 64),
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_quarantine_cycle_views(items: list[QuarantineCycle]) -> list[QuarantineCycleView]:
    views: list[QuarantineCycleView] = []
    for item in items:
        views.append(to_quarantine_cycle_view(item))
    return views


def sum_quarantine_cycle_view(view: QuarantineCycleView) -> float:
    parsed_score = float(view.score)
    return parsed_score


@dataclass
class QuarantineCycleReport:
    """Totals of quarantine cycles by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_quarantine_cycle_report(title: str, items: list[QuarantineCycle], clock: Clock) -> QuarantineCycleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return QuarantineCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def quarantine_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def merge_quarantine_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
