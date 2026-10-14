"""Rolling profile audits: the record, its stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingProfileAuditStatus(StrEnum):
    """Where a rolling profile audit is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RollingProfileAudit:
    """A rolling profile audit. Its code is unique within a tenant."""

    code: str
    title: str
    job_id: str
    row_count: int
    ratio: float
    status: RollingProfileAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingProfileAuditStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RollingProfileAuditStatus) -> bool:
        match self.status:
            case RollingProfileAuditStatus.OPEN:
                return next_ == RollingProfileAuditStatus.IN_REVIEW
            case RollingProfileAuditStatus.IN_REVIEW:
                return next_ == RollingProfileAuditStatus.REOPENED or next_ == RollingProfileAuditStatus.ARCHIVED
            case RollingProfileAuditStatus.RESOLVED:
                match next_:
                    case RollingProfileAuditStatus.REOPENED:
                        return True
                return False
            case RollingProfileAuditStatus.REOPENED:
                return next_ == RollingProfileAuditStatus.ARCHIVED
        return False

    def move_to(self, next_: RollingProfileAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling profile audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_exposure(self) -> float:
        return round(self.ratio * float(self.row_count), 2)

    def copy(self) -> RollingProfileAudit:
        return RollingProfileAudit(
            code=self.code,
            title=self.title,
            job_id=self.job_id,
            row_count=self.row_count,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rolling_profile_audit(code: str, title: str) -> RollingProfileAudit:
    """Starts a rolling profile audit in status open."""
    return RollingProfileAudit(
        code=code,
        title=title,
        job_id="",
        row_count=0,
        ratio=0.0,
        status=RollingProfileAuditStatus.OPEN,
    )


class RollingProfileAuditStore(Protocol):
    """Keeps rolling profile audits by code."""

    def find(self, code: str) -> RollingProfileAudit | None: ...

    def save(self, item: RollingProfileAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingProfileAudit]: ...


@dataclass
class MemoryRollingProfileAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingProfileAudit]
    order: list[str]

    def find(self, code: str) -> RollingProfileAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingProfileAudit) -> None:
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

    def list(self) -> list[RollingProfileAudit]:
        out: list[RollingProfileAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_profile_audit_store() -> RollingProfileAuditStore:
    return MemoryRollingProfileAuditStore(items={}, order=[])


@dataclass
class CachedRollingProfileAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingProfileAuditStore
    entries: dict[str, RollingProfileAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingProfileAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingProfileAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingProfileAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingProfileAudit]:
        return self.inner.list()


def new_cached_rolling_profile_audit_store(
    inner: MemoryRollingProfileAuditStore,
    ttl: int,
    clock: Clock,
) -> RollingProfileAuditStore:
    return CachedRollingProfileAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingProfileAuditQuery:
    """Selects rolling profile audits. Empty fields match all."""

    title: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingProfileAudit) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingProfileAudit]) -> list[RollingProfileAudit]:
        matched: list[RollingProfileAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_profile_audits(
    store: RollingProfileAuditStore,
    query: RollingProfileAuditQuery,
) -> list[RollingProfileAudit]:
    return query.apply(store.list())


@dataclass
class RollingProfileAuditReport:
    """Totals of rolling profile audits by title."""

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


def build_rolling_profile_audit_report(
    title: str,
    items: list[RollingProfileAudit],
    clock: Clock,
) -> RollingProfileAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return RollingProfileAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_rolling_profile_audit_code(code: str) -> str:
    """Puts a rolling profile audit code in its canonical RPA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RPA-"):
        return clean
    return f"RPA-{clean.replace(' ', '-')}"


def classify_rolling_profile_audit(score: float) -> str:
    """Names the band a rolling profile audit score falls in."""
    if score < 12.1:
        return "medium"
    if score < 93.7:
        return "critical"
    return "ok"


def probe_rolling_profile_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-profile-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def rolling_profile_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 39750.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 39750.0:
            break
        spent += amount
        accepted += 1
    return accepted
