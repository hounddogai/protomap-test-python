"""Seasonal guardrail audits: the record, its stores, calculation, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.variant.assignment.lenient_variant_override import (
    LenientVariantOverride,
    lenient_variant_override_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalGuardrailAuditStatus(StrEnum):
    """Where a seasonal guardrail audit is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SeasonalGuardrailAudit:
    """The record of a seasonal guardrail audit and its current status."""

    code: str
    name: str
    column: str
    schema_version: int
    partition: str
    status: SeasonalGuardrailAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalGuardrailAuditStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalGuardrailAuditStatus) -> bool:
        match self.status:
            case SeasonalGuardrailAuditStatus.CREATED:
                return next_ == SeasonalGuardrailAuditStatus.VALIDATED or next_ == SeasonalGuardrailAuditStatus.PUBLISHED
            case SeasonalGuardrailAuditStatus.VALIDATED:
                match next_:
                    case SeasonalGuardrailAuditStatus.RETIRED:
                        return True
                return False
            case SeasonalGuardrailAuditStatus.PUBLISHED:
                return next_ == SeasonalGuardrailAuditStatus.RETIRED
        return False

    def move_to(self, next_: SeasonalGuardrailAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal guardrail audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'seasonal guardrail audit'} {self.code}"

    def measured_value(self) -> float:
        return float(self.schema_version)

    def copy(self) -> SeasonalGuardrailAudit:
        return SeasonalGuardrailAudit(
            code=self.code,
            name=self.name,
            column=self.column,
            schema_version=self.schema_version,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_guardrail_audit(code: str, name: str) -> SeasonalGuardrailAudit:
    """Starts a seasonal guardrail audit in status created."""
    return SeasonalGuardrailAudit(
        code=code,
        name=name,
        column="",
        schema_version=0,
        partition="",
        status=SeasonalGuardrailAuditStatus.CREATED,
    )


class SeasonalGuardrailAuditStore(Protocol):
    """Keeps seasonal guardrail audits by code."""

    def find(self, code: str) -> SeasonalGuardrailAudit | None: ...

    def save(self, item: SeasonalGuardrailAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalGuardrailAudit]: ...


@dataclass
class MemorySeasonalGuardrailAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalGuardrailAudit]
    order: list[str]

    def find(self, code: str) -> SeasonalGuardrailAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalGuardrailAudit) -> None:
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

    def list(self) -> list[SeasonalGuardrailAudit]:
        out: list[SeasonalGuardrailAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_guardrail_audit_store() -> SeasonalGuardrailAuditStore:
    return MemorySeasonalGuardrailAuditStore(items={}, order=[])


@dataclass
class CachedSeasonalGuardrailAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalGuardrailAuditStore
    entries: dict[str, SeasonalGuardrailAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalGuardrailAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalGuardrailAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalGuardrailAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalGuardrailAudit]:
        return self.inner.list()


def new_cached_seasonal_guardrail_audit_store(
    inner: MemorySeasonalGuardrailAuditStore,
    ttl: int,
    clock: Clock,
) -> SeasonalGuardrailAuditStore:
    return CachedSeasonalGuardrailAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalGuardrailAuditQuery:
    """Selects seasonal guardrail audits. Empty fields match all."""

    name: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalGuardrailAudit) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalGuardrailAudit]) -> list[SeasonalGuardrailAudit]:
        matched: list[SeasonalGuardrailAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_guardrail_audits(
    store: SeasonalGuardrailAuditStore,
    query: SeasonalGuardrailAuditQuery,
) -> list[SeasonalGuardrailAudit]:
    return query.apply(store.list())


class SeasonalGuardrailAuditModifier(Protocol):
    """One step of the seasonal guardrail audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalGuardrailAudit, value: float) -> float: ...


@dataclass
class RoundingSeasonalGuardrailAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalGuardrailAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentSeasonalGuardrailAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalGuardrailAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameSeasonalGuardrailAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: SeasonalGuardrailAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredSeasonalGuardrailAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalGuardrailAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SeasonalGuardrailAuditEngine:
    """Runs the seasonal guardrail audit steps in order and keeps a trace of each."""

    steps: list[SeasonalGuardrailAuditModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalGuardrailAudit) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalGuardrailAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_guardrail_audit_engine() -> SeasonalGuardrailAuditEngine:
    return SeasonalGuardrailAuditEngine(
        steps=[RoundingSeasonalGuardrailAuditAdjuster(step=5.0), PercentSeasonalGuardrailAuditAdjuster(percent=6.4), NameSeasonalGuardrailAuditAdjuster(factors={"west": 0.79}), TieredSeasonalGuardrailAuditAdjuster(bounds=[12.0, 127.0, 5034.0, 5807.0], rates=[1.07, 1.09, 0.94, 1.15])],
        trace=[],
        floor=1.3,
        ceiling=97512.9,
    )


@dataclass
class SeasonalGuardrailAuditView:
    """How screens and exports show a seasonal guardrail audit."""

    code_text: str
    name: str
    column: str
    schema_version: str
    partition: str
    status_label: str


def to_seasonal_guardrail_audit_view(item: SeasonalGuardrailAudit) -> SeasonalGuardrailAuditView:
    return SeasonalGuardrailAuditView(
        code_text=item.code,
        name=truncate(item.name, 80),
        column=item.column,
        schema_version=str(item.schema_version),
        partition=item.partition,
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_guardrail_audit_views(items: list[SeasonalGuardrailAudit]) -> list[SeasonalGuardrailAuditView]:
    views: list[SeasonalGuardrailAuditView] = []
    for item in items:
        views.append(to_seasonal_guardrail_audit_view(item))
    return views


def sum_seasonal_guardrail_audit_view(view: SeasonalGuardrailAuditView) -> float:
    parsed_schema_version = int(view.schema_version)
    return float(parsed_schema_version)


@dataclass
class SeasonalGuardrailAuditReport:
    """Totals of seasonal guardrail audits by name."""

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


def build_seasonal_guardrail_audit_report(
    title: str,
    items: list[SeasonalGuardrailAudit],
    clock: Clock,
) -> SeasonalGuardrailAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalGuardrailAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_guardrail_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 47026.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 47026.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_seasonal_guardrail_audit(score: float) -> str:
    """Names the band a seasonal guardrail audit score falls in."""
    if score < 28.0:
        return "high"
    if score < 42.8:
        return "elevated"
    if score < 88.2:
        return "medium"
    return "low"


def normalize_seasonal_guardrail_audit_code(code: str) -> str:
    """Puts a seasonal guardrail audit code in its canonical SGA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SGA-"):
        return clean
    return f"SGA-{clean.replace(' ', '-')}"


def summarize_lenient_variant_overrides_for_audit(items: list[LenientVariantOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_seasonal_guardrail_audits_from_override(
    items: list[LenientVariantOverride],
) -> list[SeasonalGuardrailAudit]:
    out: list[SeasonalGuardrailAudit] = []
    for item in items:
        derived = new_seasonal_guardrail_audit(item.code + "-next", item.label())
        out.append(derived)
    return out


def allocate_seasonal_guardrail_audit(item: SeasonalGuardrailAudit) -> str:
    return lenient_variant_override_bucket(item.measured_value())
