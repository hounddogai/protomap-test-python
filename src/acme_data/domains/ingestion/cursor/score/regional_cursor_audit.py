"""Regional cursor audits: the record, its stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalCursorAuditStatus(StrEnum):
    """Where a regional cursor audit is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RegionalCursorAudit:
    """The record of a regional cursor audit and its current status."""

    code: str
    name: str
    title: str
    revision: int
    accuracy: float
    status: RegionalCursorAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalCursorAuditStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalCursorAuditStatus) -> bool:
        match self.status:
            case RegionalCursorAuditStatus.CREATED:
                return next_ == RegionalCursorAuditStatus.VALIDATED
            case RegionalCursorAuditStatus.VALIDATED:
                return next_ == RegionalCursorAuditStatus.PUBLISHED
            case RegionalCursorAuditStatus.PUBLISHED:
                match next_:
                    case RegionalCursorAuditStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalCursorAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional cursor audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_total(self) -> float:
        return round(self.accuracy * float(self.revision), 2)

    def copy(self) -> RegionalCursorAudit:
        return RegionalCursorAudit(
            code=self.code,
            name=self.name,
            title=self.title,
            revision=self.revision,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_cursor_audit(code: str, name: str) -> RegionalCursorAudit:
    """Starts a regional cursor audit in status created."""
    return RegionalCursorAudit(
        code=code,
        name=name,
        title="",
        revision=0,
        accuracy=0.0,
        status=RegionalCursorAuditStatus.CREATED,
    )


class RegionalCursorAuditStore(Protocol):
    """Keeps regional cursor audits by code."""

    def find(self, code: str) -> RegionalCursorAudit | None: ...

    def save(self, item: RegionalCursorAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalCursorAudit]: ...


@dataclass
class MemoryRegionalCursorAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalCursorAudit]
    order: list[str]

    def find(self, code: str) -> RegionalCursorAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalCursorAudit) -> None:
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

    def list(self) -> list[RegionalCursorAudit]:
        out: list[RegionalCursorAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_cursor_audit_store() -> RegionalCursorAuditStore:
    return MemoryRegionalCursorAuditStore(items={}, order=[])


@dataclass
class CachedRegionalCursorAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalCursorAuditStore
    entries: dict[str, RegionalCursorAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalCursorAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalCursorAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalCursorAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalCursorAudit]:
        return self.inner.list()


def new_cached_regional_cursor_audit_store(
    inner: MemoryRegionalCursorAuditStore,
    ttl: int,
    clock: Clock,
) -> RegionalCursorAuditStore:
    return CachedRegionalCursorAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalCursorAuditQuery:
    """Selects regional cursor audits. Empty fields match all."""

    name: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalCursorAudit) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalCursorAudit]) -> list[RegionalCursorAudit]:
        matched: list[RegionalCursorAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_cursor_audits(
    store: RegionalCursorAuditStore,
    query: RegionalCursorAuditQuery,
) -> list[RegionalCursorAudit]:
    return query.apply(store.list())


@dataclass
class RegionalCursorAuditReport:
    """Totals of regional cursor audits by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_regional_cursor_audit_report(
    title: str,
    items: list[RegionalCursorAudit],
    clock: Clock,
) -> RegionalCursorAuditReport:
    groups: dict[str, list[RegionalCursorAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalCursorAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return RegionalCursorAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def regional_cursor_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def probe_regional_cursor_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-cursor-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_regional_cursor_audit(score: float) -> str:
    """Names the band a regional cursor audit score falls in."""
    if score < 15.3:
        return "medium"
    if score < 38.1:
        return "critical"
    if score < 64.4:
        return "minimal"
    if score < 72.7:
        return "low"
    return "ok"
