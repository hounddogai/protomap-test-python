"""Variant audits: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class VariantAuditStatus(StrEnum):
    """Where a variant audit is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class VariantAudit:
    """A variant audit as the variant team keeps it."""

    code: str
    name: str
    minimum: float
    label: str
    duration_minutes: int
    region: str
    notes: str
    schema_version: int
    status: VariantAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantAuditStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: VariantAuditStatus) -> bool:
        match self.status:
            case VariantAuditStatus.DRAFT:
                match next_:
                    case VariantAuditStatus.PENDING:
                        return True
                return False
            case VariantAuditStatus.PENDING:
                match next_:
                    case VariantAuditStatus.ACTIVE | VariantAuditStatus.SUSPENDED:
                        return True
                return False
            case VariantAuditStatus.ACTIVE:
                return next_ == VariantAuditStatus.CLOSED
            case VariantAuditStatus.SUSPENDED:
                match next_:
                    case VariantAuditStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: VariantAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_exposure(self) -> float:
        return round(float(self.duration_minutes) + self.minimum, 2)

    def copy(self) -> VariantAudit:
        return VariantAudit(
            code=self.code,
            name=self.name,
            minimum=self.minimum,
            label=self.label,
            duration_minutes=self.duration_minutes,
            region=self.region,
            notes=self.notes,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_variant_audit(code: str, name: str) -> VariantAudit:
    """Starts a variant audit in status draft."""
    return VariantAudit(
        code=code,
        name=name,
        minimum=0.0,
        label="",
        duration_minutes=0,
        region="",
        notes="",
        schema_version=0,
        status=VariantAuditStatus.DRAFT,
    )


class VariantAuditStore(Protocol):
    """Keeps variant audits by code."""

    def find(self, code: str) -> VariantAudit | None: ...

    def save(self, item: VariantAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[VariantAudit]: ...


@dataclass
class MemoryVariantAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, VariantAudit]
    order: list[str]

    def find(self, code: str) -> VariantAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: VariantAudit) -> None:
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

    def list(self) -> list[VariantAudit]:
        out: list[VariantAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_variant_audit_store() -> VariantAuditStore:
    return MemoryVariantAuditStore(items={}, order=[])


@dataclass
class CachedVariantAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryVariantAuditStore
    entries: dict[str, VariantAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> VariantAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> VariantAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: VariantAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[VariantAudit]:
        return self.inner.list()


def new_cached_variant_audit_store(inner: MemoryVariantAuditStore, ttl: int, clock: Clock) -> VariantAuditStore:
    return CachedVariantAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class VariantAuditQuery:
    """Selects variant audits. Empty fields match all."""

    region: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: VariantAudit) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[VariantAudit]) -> list[VariantAudit]:
        matched: list[VariantAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_variant_audits(store: VariantAuditStore, query: VariantAuditQuery) -> list[VariantAudit]:
    return query.apply(store.list())


class VariantAuditStep(Protocol):
    """One step of the variant audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: VariantAudit, value: float) -> float: ...


@dataclass
class RegionVariantAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: VariantAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedVariantAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: VariantAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingVariantAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: VariantAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class VariantAuditEngine:
    """Runs the variant audit steps in order and keeps a trace of each."""

    steps: list[VariantAuditStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: VariantAudit) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[VariantAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_variant_audit_engine(flags: Registry) -> VariantAuditEngine:
    return VariantAuditEngine(
        steps=[RegionVariantAuditAdjuster(factors={"retail": 1.13, "east": 1.13, "central": 1.28}), FlaggedVariantAuditAdjuster(flags=flags, flag="variant-audit-pending", percent=-0.6), RoundingVariantAuditAdjuster(step=5.0)],
        trace=[],
        floor=1.6,
        ceiling=41224.9,
    )


@dataclass
class VariantAuditView:
    """How screens and exports show a variant audit."""

    code_text: str
    name: str
    minimum: str
    label: str
    duration_minutes: str
    region: str
    notes: str
    schema_version: str
    status_label: str


def to_variant_audit_view(item: VariantAudit) -> VariantAuditView:
    return VariantAuditView(
        code_text=item.code,
        name=item.name,
        minimum=format(item.minimum, ".2f"),
        label=item.label,
        duration_minutes=str(item.duration_minutes),
        region=item.region,
        notes=item.notes,
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_variant_audit_views(items: list[VariantAudit]) -> list[VariantAuditView]:
    views: list[VariantAuditView] = []
    for item in items:
        views.append(to_variant_audit_view(item))
    return views


def sum_variant_audit_view(view: VariantAuditView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_schema_version = int(view.schema_version)
    return parsed_minimum + float(parsed_duration_minutes) + float(parsed_schema_version)


@dataclass
class VariantAuditReport:
    """Totals of variant audits by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_variant_audit_report(title: str, items: list[VariantAudit], clock: Clock) -> VariantAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return VariantAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_variant_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def variant_audit_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_variant_audit(score: float) -> str:
    """Names the band a variant audit score falls in."""
    if score < 5.4:
        return "minimal"
    if score < 49.1:
        return "ok"
    if score < 52.4:
        return "medium"
    return "high"


def variant_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
