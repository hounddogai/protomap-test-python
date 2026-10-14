"""Regional dimension audits: the record, its stores, views, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.rule.join_path_exception import (
    JoinPathException,
    join_path_exception_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalDimensionAuditStatus(StrEnum):
    """Where a regional dimension audit is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RegionalDimensionAudit:
    """A regional dimension audit as the dimension team keeps it."""

    code: str
    label: str
    checksum: str
    owner_team: str
    name: str
    summary: str
    score: float
    status: RegionalDimensionAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalDimensionAuditStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RegionalDimensionAuditStatus) -> bool:
        match self.status:
            case RegionalDimensionAuditStatus.DRAFT:
                return next_ == RegionalDimensionAuditStatus.ACTIVE or next_ == RegionalDimensionAuditStatus.SUSPENDED
            case RegionalDimensionAuditStatus.PENDING:
                match next_:
                    case RegionalDimensionAuditStatus.CLOSED:
                        return True
                return False
            case RegionalDimensionAuditStatus.ACTIVE:
                match next_:
                    case RegionalDimensionAuditStatus.CLOSED:
                        return True
                return False
            case RegionalDimensionAuditStatus.SUSPENDED:
                match next_:
                    case RegionalDimensionAuditStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalDimensionAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional dimension audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> RegionalDimensionAudit:
        return RegionalDimensionAudit(
            code=self.code,
            label=self.label,
            checksum=self.checksum,
            owner_team=self.owner_team,
            name=self.name,
            summary=self.summary,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_regional_dimension_audit(code: str, label: str) -> RegionalDimensionAudit:
    """Starts a regional dimension audit in status draft."""
    return RegionalDimensionAudit(
        code=code,
        label=label,
        checksum="",
        owner_team="",
        name="",
        summary="",
        score=0.0,
        status=RegionalDimensionAuditStatus.DRAFT,
    )


class RegionalDimensionAuditStore(Protocol):
    """Keeps regional dimension audits by code."""

    def find(self, code: str) -> RegionalDimensionAudit | None: ...

    def save(self, item: RegionalDimensionAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalDimensionAudit]: ...


@dataclass
class MemoryRegionalDimensionAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalDimensionAudit]
    order: list[str]

    def find(self, code: str) -> RegionalDimensionAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalDimensionAudit) -> None:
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

    def list(self) -> list[RegionalDimensionAudit]:
        out: list[RegionalDimensionAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_dimension_audit_store() -> RegionalDimensionAuditStore:
    return MemoryRegionalDimensionAuditStore(items={}, order=[])


@dataclass
class CachedRegionalDimensionAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalDimensionAuditStore
    entries: dict[str, RegionalDimensionAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalDimensionAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalDimensionAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalDimensionAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalDimensionAudit]:
        return self.inner.list()


def new_cached_regional_dimension_audit_store(
    inner: MemoryRegionalDimensionAuditStore,
    ttl: int,
    clock: Clock,
) -> RegionalDimensionAuditStore:
    return CachedRegionalDimensionAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalDimensionAuditQuery:
    """Selects regional dimension audits. Empty fields match all."""

    owner_team: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalDimensionAudit) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalDimensionAudit]) -> list[RegionalDimensionAudit]:
        matched: list[RegionalDimensionAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_dimension_audits(
    store: RegionalDimensionAuditStore,
    query: RegionalDimensionAuditQuery,
) -> list[RegionalDimensionAudit]:
    return query.apply(store.list())


@dataclass
class RegionalDimensionAuditView:
    """How screens and exports show a regional dimension audit."""

    code: str
    label: str
    checksum: str
    owner_team: str
    name_text: str
    summary: str
    score_text: str
    status_label: str


def to_regional_dimension_audit_view(item: RegionalDimensionAudit) -> RegionalDimensionAuditView:
    return RegionalDimensionAuditView(
        code=item.code,
        label=truncate(item.label, 120),
        checksum=truncate(item.checksum, 64),
        owner_team=item.owner_team,
        name_text=item.name,
        summary=item.summary,
        score_text=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_dimension_audit_views(items: list[RegionalDimensionAudit]) -> list[RegionalDimensionAuditView]:
    views: list[RegionalDimensionAuditView] = []
    for item in items:
        views.append(to_regional_dimension_audit_view(item))
    return views


def sum_regional_dimension_audit_view(view: RegionalDimensionAuditView) -> float:
    parsed_score = float(view.score_text)
    return parsed_score


@dataclass
class RegionalDimensionAuditReport:
    """Totals of regional dimension audits by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_regional_dimension_audit_report(
    title: str,
    items: list[RegionalDimensionAudit],
    clock: Clock,
) -> RegionalDimensionAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return RegionalDimensionAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def regional_dimension_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 43651.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 43651.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_regional_dimension_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-dimension-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_join_path_exceptions_for_audit(items: list[JoinPathException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_regional_dimension_audits_from_exception(items: list[JoinPathException]) -> list[RegionalDimensionAudit]:
    out: list[RegionalDimensionAudit] = []
    for item in items:
        derived = new_regional_dimension_audit(item.code + "-copy", item.label())
        out.append(derived)
    return out


def balance_regional_dimension_audit(item: RegionalDimensionAudit) -> str:
    return join_path_exception_bucket(item.measured_value())
