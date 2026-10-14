"""Manual backfill audits: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualBackfillAuditStatus(StrEnum):
    """Where a manual backfill audit is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ManualBackfillAudit:
    """The record of a manual backfill audit and its current status."""

    code: str
    label: str
    budget: float
    version: int
    expires_at: int
    starts_at: int
    batch_size: int
    ends_at: int
    status: ManualBackfillAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualBackfillAuditStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ManualBackfillAuditStatus) -> bool:
        match self.status:
            case ManualBackfillAuditStatus.PLANNED:
                return next_ == ManualBackfillAuditStatus.COMPLETED or next_ == ManualBackfillAuditStatus.CANCELLED
            case ManualBackfillAuditStatus.SCHEDULED:
                match next_:
                    case ManualBackfillAuditStatus.IN_PROGRESS:
                        return True
                return False
            case ManualBackfillAuditStatus.IN_PROGRESS:
                return next_ == ManualBackfillAuditStatus.CANCELLED
            case ManualBackfillAuditStatus.COMPLETED:
                match next_:
                    case ManualBackfillAuditStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualBackfillAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual backfill audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{'manual backfill audit'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.starts_at) - float(self.version), 2)

    def copy(self) -> ManualBackfillAudit:
        return ManualBackfillAudit(
            code=self.code,
            label=self.label,
            budget=self.budget,
            version=self.version,
            expires_at=self.expires_at,
            starts_at=self.starts_at,
            batch_size=self.batch_size,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_backfill_audit(code: str, label: str) -> ManualBackfillAudit:
    """Starts a manual backfill audit in status planned."""
    return ManualBackfillAudit(
        code=code,
        label=label,
        budget=0.0,
        version=0,
        expires_at=0,
        starts_at=0,
        batch_size=0,
        ends_at=0,
        status=ManualBackfillAuditStatus.PLANNED,
    )


class ManualBackfillAuditStore(Protocol):
    """Keeps manual backfill audits by code."""

    def find(self, code: str) -> ManualBackfillAudit | None: ...

    def save(self, item: ManualBackfillAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualBackfillAudit]: ...


@dataclass
class MemoryManualBackfillAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualBackfillAudit]
    order: list[str]

    def find(self, code: str) -> ManualBackfillAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualBackfillAudit) -> None:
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

    def list(self) -> list[ManualBackfillAudit]:
        out: list[ManualBackfillAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_backfill_audit_store() -> ManualBackfillAuditStore:
    return MemoryManualBackfillAuditStore(items={}, order=[])


@dataclass
class CachedManualBackfillAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualBackfillAuditStore
    entries: dict[str, ManualBackfillAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualBackfillAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualBackfillAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualBackfillAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualBackfillAudit]:
        return self.inner.list()


def new_cached_manual_backfill_audit_store(
    inner: MemoryManualBackfillAuditStore,
    ttl: int,
    clock: Clock,
) -> ManualBackfillAuditStore:
    return CachedManualBackfillAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualBackfillAuditQuery:
    """Selects manual backfill audits. Empty fields match all."""

    label: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualBackfillAudit) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualBackfillAudit]) -> list[ManualBackfillAudit]:
        matched: list[ManualBackfillAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_backfill_audits(
    store: ManualBackfillAuditStore,
    query: ManualBackfillAuditQuery,
) -> list[ManualBackfillAudit]:
    return query.apply(store.list())


class ManualBackfillAuditFactor(Protocol):
    """One step of the manual backfill audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualBackfillAudit, value: float) -> float: ...


@dataclass
class TieredManualBackfillAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualBackfillAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapManualBackfillAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualBackfillAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelManualBackfillAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ManualBackfillAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentManualBackfillAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualBackfillAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumManualBackfillAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualBackfillAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ManualBackfillAuditEngine:
    """Runs the manual backfill audit steps in order and keeps a trace of each."""

    steps: list[ManualBackfillAuditFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualBackfillAudit) -> float:
        current = item.effective_load()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualBackfillAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_backfill_audit_engine() -> ManualBackfillAuditEngine:
    return ManualBackfillAuditEngine(
        steps=[TieredManualBackfillAuditAdjuster(bounds=[3602.0, 8710.0], rates=[0.96, 0.9]), CapManualBackfillAuditAdjuster(cap=11706.0), LabelManualBackfillAuditAdjuster(factors={"north": 1.15, "retail": 0.94, "west": 0.8}), PercentManualBackfillAuditAdjuster(percent=16.8), MinimumManualBackfillAuditAdjuster(minimum=7.7)],
        trace=[],
        floor=4.7,
        ceiling=62630.5,
    )


@dataclass
class ManualBackfillAuditView:
    """How screens and exports show a manual backfill audit."""

    code: str
    label_text: str
    budget_text: str
    version_text: str
    expires_at_text: str
    starts_at: str
    batch_size: str
    ends_at_text: str
    status_label: str


def to_manual_backfill_audit_view(item: ManualBackfillAudit) -> ManualBackfillAuditView:
    return ManualBackfillAuditView(
        code=item.code,
        label_text=item.label,
        budget_text=format(item.budget, ".2f"),
        version_text=str(item.version),
        expires_at_text=str(item.expires_at),
        starts_at=str(item.starts_at),
        batch_size=str(item.batch_size),
        ends_at_text=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_manual_backfill_audit_views(items: list[ManualBackfillAudit]) -> list[ManualBackfillAuditView]:
    views: list[ManualBackfillAuditView] = []
    for item in items:
        views.append(to_manual_backfill_audit_view(item))
    return views


def sum_manual_backfill_audit_view(view: ManualBackfillAuditView) -> float:
    parsed_budget = float(view.budget_text)
    parsed_version = int(view.version_text)
    parsed_expires_at = int(view.expires_at_text)
    return parsed_budget + float(parsed_version) + float(parsed_expires_at)


@dataclass
class ManualBackfillAuditReport:
    """Totals of manual backfill audits by label."""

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


def build_manual_backfill_audit_report(
    title: str,
    items: list[ManualBackfillAudit],
    clock: Clock,
) -> ManualBackfillAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return ManualBackfillAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def manual_backfill_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def manual_backfill_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 27486.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 27486.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_manual_backfill_audit_code(code: str) -> str:
    """Puts a manual backfill audit code in its canonical MBA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MBA-"):
        return clean
    return f"MBA-{clean.replace(' ', '-')}"
