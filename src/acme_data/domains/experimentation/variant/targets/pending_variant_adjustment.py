"""Pending variant adjustments: the record, its validation rules, stores, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.allocation.pending_guardrail_budget import PendingGuardrailBudget
from acme_data.domains.experimentation.guardrail.allocation.scheduled_guardrail_agreement import (
    scheduled_guardrail_agreement_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingVariantAdjustmentStatus(StrEnum):
    """Where a pending variant adjustment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PendingVariantAdjustment:
    """One pending variant adjustment, with what the planners need to act on it."""

    code: str
    title: str
    timezone: str
    priority: int
    margin: float
    tags: list[str]
    budget: float
    created_at: int
    minimum: float
    checksum: str
    status: PendingVariantAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingVariantAdjustmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PendingVariantAdjustmentStatus) -> bool:
        match self.status:
            case PendingVariantAdjustmentStatus.REQUESTED:
                return next_ == PendingVariantAdjustmentStatus.GRANTED
            case PendingVariantAdjustmentStatus.GRANTED:
                match next_:
                    case PendingVariantAdjustmentStatus.REVOKED:
                        return True
                return False
            case PendingVariantAdjustmentStatus.REVOKED:
                return next_ == PendingVariantAdjustmentStatus.EXPIRED
        return False

    def move_to(self, next_: PendingVariantAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending variant adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_value(self) -> float:
        return round(self.margin + self.minimum, 2)

    def copy(self) -> PendingVariantAdjustment:
        return PendingVariantAdjustment(
            code=self.code,
            title=self.title,
            timezone=self.timezone,
            priority=self.priority,
            margin=self.margin,
            tags=self.tags,
            budget=self.budget,
            created_at=self.created_at,
            minimum=self.minimum,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_variant_adjustment(code: str, title: str) -> PendingVariantAdjustment:
    """Starts a pending variant adjustment in status requested."""
    return PendingVariantAdjustment(
        code=code,
        title=title,
        timezone="",
        priority=0,
        margin=0.0,
        tags=[],
        budget=0.0,
        created_at=0,
        minimum=0.0,
        checksum="",
        status=PendingVariantAdjustmentStatus.REQUESTED,
    )


class PendingVariantAdjustmentRule(Protocol):
    """A rule a pending variant adjustment must pass. Check returns its problems, or none."""

    def check(self, item: PendingVariantAdjustment) -> list[str]: ...


@dataclass
class PendingVariantAdjustmentTimezoneLengthRule:
    max_length: int

    def check(self, item: PendingVariantAdjustment) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingVariantAdjustmentRequiredTimezoneRule:
    message: str

    def check(self, item: PendingVariantAdjustment) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingVariantAdjustmentBudgetRangeRule:
    min: float
    max: float

    def check(self, item: PendingVariantAdjustment) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class PendingVariantAdjustmentMarginRangeRule:
    min: float
    max: float

    def check(self, item: PendingVariantAdjustment) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingVariantAdjustmentRequiredTitleRule:
    message: str

    def check(self, item: PendingVariantAdjustment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingVariantAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: PendingVariantAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingVariantAdjustmentValidator:
    """Runs every rule of a pending variant adjustment."""

    rules: list[PendingVariantAdjustmentRule]

    def validate(self, item: PendingVariantAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingVariantAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingVariantAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_variant_adjustment_validator() -> PendingVariantAdjustmentValidator:
    return PendingVariantAdjustmentValidator(
        rules=[PendingVariantAdjustmentTimezoneLengthRule(max_length=3600), PendingVariantAdjustmentRequiredTimezoneRule(message="pending variant adjustment needs an entry"), PendingVariantAdjustmentBudgetRangeRule(min=1.6, max=585.4), PendingVariantAdjustmentMarginRangeRule(min=4.4, max=2045.1), PendingVariantAdjustmentRequiredTitleRule(message="pending variant adjustment needs this field"), PendingVariantAdjustmentRequiredCodeRule(message="pending variant adjustment needs an entry")],
    )


class PendingVariantAdjustmentStore(Protocol):
    """Keeps pending variant adjustments by code."""

    def find(self, code: str) -> PendingVariantAdjustment | None: ...

    def save(self, item: PendingVariantAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingVariantAdjustment]: ...


@dataclass
class MemoryPendingVariantAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingVariantAdjustment]
    order: list[str]

    def find(self, code: str) -> PendingVariantAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingVariantAdjustment) -> None:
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

    def list(self) -> list[PendingVariantAdjustment]:
        out: list[PendingVariantAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_variant_adjustment_store() -> PendingVariantAdjustmentStore:
    return MemoryPendingVariantAdjustmentStore(items={}, order=[])


@dataclass
class CachedPendingVariantAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingVariantAdjustmentStore
    entries: dict[str, PendingVariantAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingVariantAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingVariantAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingVariantAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingVariantAdjustment]:
        return self.inner.list()


def new_cached_pending_variant_adjustment_store(
    inner: MemoryPendingVariantAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> PendingVariantAdjustmentStore:
    return CachedPendingVariantAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingVariantAdjustmentQuery:
    """Selects pending variant adjustments. Empty fields match all."""

    title: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingVariantAdjustment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingVariantAdjustment]) -> list[PendingVariantAdjustment]:
        matched: list[PendingVariantAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_variant_adjustments(
    store: PendingVariantAdjustmentStore,
    query: PendingVariantAdjustmentQuery,
) -> list[PendingVariantAdjustment]:
    return query.apply(store.list())


@dataclass
class PendingVariantAdjustmentReport:
    """Totals of pending variant adjustments by title."""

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


def build_pending_variant_adjustment_report(
    title: str,
    items: list[PendingVariantAdjustment],
    clock: Clock,
) -> PendingVariantAdjustmentReport:
    groups: dict[str, list[PendingVariantAdjustment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingVariantAdjustment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return PendingVariantAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_pending_variant_adjustment(score: float) -> str:
    """Names the band a pending variant adjustment score falls in."""
    if score < 36.4:
        return "critical"
    if score < 74.8:
        return "medium"
    return "watch"


def pending_variant_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.29
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_pending_variant_adjustment_code(code: str) -> str:
    """Puts a pending variant adjustment code in its canonical PVA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PVA-"):
        return clean
    return f"PVA-{clean.replace(' ', '-')}"


def pending_variant_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_pending_guardrail_budgets_for_adjustment(items: list[PendingGuardrailBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_pending_variant_adjustments_from_budget(
    items: list[PendingGuardrailBudget],
) -> list[PendingVariantAdjustment]:
    out: list[PendingVariantAdjustment] = []
    for item in items:
        derived = new_pending_variant_adjustment(item.code + "-copy", item.label())
        out.append(derived)
    return out


def match_pending_variant_adjustment(item: PendingVariantAdjustment) -> str:
    return scheduled_guardrail_agreement_bucket(item.effective_value())
