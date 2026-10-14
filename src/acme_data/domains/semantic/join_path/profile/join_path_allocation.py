"""Join path allocations: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class JoinPathAllocationStatus(StrEnum):
    """Where a join path allocation is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class JoinPathAllocation:
    """The record of a join path allocation and its current status."""

    code: str
    name: str
    country: str
    expires_at: int
    currency: str
    maximum: float
    sequence: int
    channel: str
    bytes_scanned: int
    quantity: int
    status: JoinPathAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathAllocationStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: JoinPathAllocationStatus) -> bool:
        match self.status:
            case JoinPathAllocationStatus.OPEN:
                return next_ == JoinPathAllocationStatus.IN_REVIEW or next_ == JoinPathAllocationStatus.REOPENED
            case JoinPathAllocationStatus.IN_REVIEW:
                match next_:
                    case JoinPathAllocationStatus.REOPENED | JoinPathAllocationStatus.ARCHIVED:
                        return True
                return False
            case JoinPathAllocationStatus.RESOLVED:
                return next_ == JoinPathAllocationStatus.REOPENED or next_ == JoinPathAllocationStatus.ARCHIVED
            case JoinPathAllocationStatus.REOPENED:
                match next_:
                    case JoinPathAllocationStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: JoinPathAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_volume(self) -> float:
        return round(self.maximum - float(self.quantity), 2)

    def copy(self) -> JoinPathAllocation:
        return JoinPathAllocation(
            code=self.code,
            name=self.name,
            country=self.country,
            expires_at=self.expires_at,
            currency=self.currency,
            maximum=self.maximum,
            sequence=self.sequence,
            channel=self.channel,
            bytes_scanned=self.bytes_scanned,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_join_path_allocation(code: str, name: str) -> JoinPathAllocation:
    """Starts a join path allocation in status open."""
    return JoinPathAllocation(
        code=code,
        name=name,
        country="",
        expires_at=0,
        currency="",
        maximum=0.0,
        sequence=0,
        channel="",
        bytes_scanned=0,
        quantity=0,
        status=JoinPathAllocationStatus.OPEN,
    )


class JoinPathAllocationRule(Protocol):
    """A rule a join path allocation must pass. Check returns its problems, or none."""

    def check(self, item: JoinPathAllocation) -> list[str]: ...


@dataclass
class JoinPathAllocationAllowedChannelRule:
    allowed: list[str]

    def check(self, item: JoinPathAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is above maximum"]
        return []


@dataclass
class JoinPathAllocationCodeLengthRule:
    max_length: int

    def check(self, item: JoinPathAllocation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathAllocationCodePrefixRule:
    prefix: str

    def check(self, item: JoinPathAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class JoinPathAllocationValidator:
    """Runs every rule of a join path allocation."""

    rules: list[JoinPathAllocationRule]

    def validate(self, item: JoinPathAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: JoinPathAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[JoinPathAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_join_path_allocation_validator() -> JoinPathAllocationValidator:
    return JoinPathAllocationValidator(
        rules=[JoinPathAllocationAllowedChannelRule(allowed=["batched", "rolling", "rolling"]), JoinPathAllocationCodeLengthRule(max_length=32), JoinPathAllocationCodePrefixRule(prefix="Q")],
    )


class JoinPathAllocationStore(Protocol):
    """Keeps join path allocations by code."""

    def find(self, code: str) -> JoinPathAllocation | None: ...

    def save(self, item: JoinPathAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathAllocation]: ...


@dataclass
class MemoryJoinPathAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathAllocation]
    order: list[str]

    def find(self, code: str) -> JoinPathAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathAllocation) -> None:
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

    def list(self) -> list[JoinPathAllocation]:
        out: list[JoinPathAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_allocation_store() -> JoinPathAllocationStore:
    return MemoryJoinPathAllocationStore(items={}, order=[])


@dataclass
class CachedJoinPathAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathAllocationStore
    entries: dict[str, JoinPathAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathAllocation]:
        return self.inner.list()


def new_cached_join_path_allocation_store(
    inner: MemoryJoinPathAllocationStore,
    ttl: int,
    clock: Clock,
) -> JoinPathAllocationStore:
    return CachedJoinPathAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class JoinPathAllocationQuery:
    """Selects join path allocations. Empty fields match all."""

    country: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathAllocation) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathAllocation]) -> list[JoinPathAllocation]:
        matched: list[JoinPathAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_allocations(
    store: JoinPathAllocationStore,
    query: JoinPathAllocationQuery,
) -> list[JoinPathAllocation]:
    return query.apply(store.list())


@dataclass
class JoinPathAllocationView:
    """How screens and exports show a join path allocation."""

    code_text: str
    name: str
    country: str
    expires_at: str
    currency: str
    maximum: str
    sequence: str
    channel_text: str
    bytes_scanned: str
    quantity: str
    status_label: str


def to_join_path_allocation_view(item: JoinPathAllocation) -> JoinPathAllocationView:
    return JoinPathAllocationView(
        code_text=item.code,
        name=truncate(item.name, 120),
        country=item.country,
        expires_at=str(item.expires_at),
        currency=item.currency,
        maximum=format(item.maximum, ".2f"),
        sequence=str(item.sequence),
        channel_text=item.channel,
        bytes_scanned=str(item.bytes_scanned),
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_join_path_allocation_views(items: list[JoinPathAllocation]) -> list[JoinPathAllocationView]:
    views: list[JoinPathAllocationView] = []
    for item in items:
        views.append(to_join_path_allocation_view(item))
    return views


def sum_join_path_allocation_view(view: JoinPathAllocationView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_maximum = float(view.maximum)
    parsed_sequence = int(view.sequence)
    return float(parsed_expires_at) + parsed_maximum + float(parsed_sequence)


@dataclass
class JoinPathAllocationReport:
    """Totals of join path allocations by country."""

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


def build_join_path_allocation_report(
    title: str,
    items: list[JoinPathAllocation],
    clock: Clock,
) -> JoinPathAllocationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return JoinPathAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def join_path_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def normalize_join_path_allocation_code(code: str) -> str:
    """Puts a join path allocation code in its canonical JPA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("JPA-"):
        return clean
    return f"JPA-{clean.replace(' ', '-')}"


def classify_join_path_allocation(score: float) -> str:
    """Names the band a join path allocation score falls in."""
    if score < 18.5:
        return "minimal"
    if score < 81.8:
        return "watch"
    if score < 85.8:
        return "medium"
    return "critical"


def join_path_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 50442.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 50442.0:
            break
        spent += amount
        accepted += 1
    return accepted
