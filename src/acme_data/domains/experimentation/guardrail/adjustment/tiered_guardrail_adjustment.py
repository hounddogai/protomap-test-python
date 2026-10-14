"""Tiered guardrail adjustments: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredGuardrailAdjustmentStatus(StrEnum):
    """Where a tiered guardrail adjustment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TieredGuardrailAdjustment:
    """A tiered guardrail adjustment. Its code is unique within a tenant."""

    code: str
    title: str
    region: str
    sample_rate: float
    ceiling: float
    source: str
    category: str
    status: TieredGuardrailAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredGuardrailAdjustmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TieredGuardrailAdjustmentStatus) -> bool:
        match self.status:
            case TieredGuardrailAdjustmentStatus.PROPOSED:
                return next_ == TieredGuardrailAdjustmentStatus.APPROVED or next_ == TieredGuardrailAdjustmentStatus.WITHDRAWN
            case TieredGuardrailAdjustmentStatus.APPROVED:
                return next_ == TieredGuardrailAdjustmentStatus.REJECTED
            case TieredGuardrailAdjustmentStatus.REJECTED:
                return next_ == TieredGuardrailAdjustmentStatus.WITHDRAWN
        return False

    def move_to(self, next_: TieredGuardrailAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered guardrail adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_total(self) -> float:
        return round(self.sample_rate - self.ceiling, 2)

    def copy(self) -> TieredGuardrailAdjustment:
        return TieredGuardrailAdjustment(
            code=self.code,
            title=self.title,
            region=self.region,
            sample_rate=self.sample_rate,
            ceiling=self.ceiling,
            source=self.source,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_tiered_guardrail_adjustment(code: str, title: str) -> TieredGuardrailAdjustment:
    """Starts a tiered guardrail adjustment in status proposed."""
    return TieredGuardrailAdjustment(
        code=code,
        title=title,
        region="",
        sample_rate=0.0,
        ceiling=0.0,
        source="",
        category="",
        status=TieredGuardrailAdjustmentStatus.PROPOSED,
    )


class TieredGuardrailAdjustmentRule(Protocol):
    """A rule a tiered guardrail adjustment must pass. Check returns its problems, or none."""

    def check(self, item: TieredGuardrailAdjustment) -> list[str]: ...


@dataclass
class TieredGuardrailAdjustmentRegionLengthRule:
    max_length: int

    def check(self, item: TieredGuardrailAdjustment) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredGuardrailAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: TieredGuardrailAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredGuardrailAdjustmentAllowedSourceRule:
    allowed: list[str]

    def check(self, item: TieredGuardrailAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.source) in self.allowed:
            return [f"source {item.source} is below minimum"]
        return []


@dataclass
class TieredGuardrailAdjustmentValidator:
    """Runs every rule of a tiered guardrail adjustment."""

    rules: list[TieredGuardrailAdjustmentRule]

    def validate(self, item: TieredGuardrailAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredGuardrailAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredGuardrailAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_guardrail_adjustment_validator() -> TieredGuardrailAdjustmentValidator:
    return TieredGuardrailAdjustmentValidator(
        rules=[TieredGuardrailAdjustmentRegionLengthRule(max_length=80), TieredGuardrailAdjustmentRequiredCodeRule(message="tiered guardrail adjustment needs an entry"), TieredGuardrailAdjustmentAllowedSourceRule(allowed=[])],
    )


class TieredGuardrailAdjustmentStore(Protocol):
    """Keeps tiered guardrail adjustments by code."""

    def find(self, code: str) -> TieredGuardrailAdjustment | None: ...

    def save(self, item: TieredGuardrailAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredGuardrailAdjustment]: ...


@dataclass
class MemoryTieredGuardrailAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredGuardrailAdjustment]
    order: list[str]

    def find(self, code: str) -> TieredGuardrailAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredGuardrailAdjustment) -> None:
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

    def list(self) -> list[TieredGuardrailAdjustment]:
        out: list[TieredGuardrailAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_guardrail_adjustment_store() -> TieredGuardrailAdjustmentStore:
    return MemoryTieredGuardrailAdjustmentStore(items={}, order=[])


@dataclass
class CachedTieredGuardrailAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredGuardrailAdjustmentStore
    entries: dict[str, TieredGuardrailAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredGuardrailAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredGuardrailAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredGuardrailAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredGuardrailAdjustment]:
        return self.inner.list()


def new_cached_tiered_guardrail_adjustment_store(
    inner: MemoryTieredGuardrailAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> TieredGuardrailAdjustmentStore:
    return CachedTieredGuardrailAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredGuardrailAdjustmentQuery:
    """Selects tiered guardrail adjustments. Empty fields match all."""

    region: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredGuardrailAdjustment) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredGuardrailAdjustment]) -> list[TieredGuardrailAdjustment]:
        matched: list[TieredGuardrailAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_guardrail_adjustments(
    store: TieredGuardrailAdjustmentStore,
    query: TieredGuardrailAdjustmentQuery,
) -> list[TieredGuardrailAdjustment]:
    return query.apply(store.list())


@dataclass
class TieredGuardrailAdjustmentReport:
    """Totals of tiered guardrail adjustments by region."""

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


def build_tiered_guardrail_adjustment_report(
    title: str,
    items: list[TieredGuardrailAdjustment],
    clock: Clock,
) -> TieredGuardrailAdjustmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return TieredGuardrailAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_tiered_guardrail_adjustment_code(code: str) -> str:
    """Puts a tiered guardrail adjustment code in its canonical TGA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TGA-"):
        return clean
    return f"TGA-{clean.replace(' ', '-')}"


def tiered_guardrail_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.22
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
