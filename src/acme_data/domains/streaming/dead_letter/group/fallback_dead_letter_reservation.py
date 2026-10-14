"""Fallback dead letter reservations: the record, its validation rules, stores, calculation, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.window.schema_audit import schema_audit_bucket
from acme_data.domains.streaming.schema.window.tiered_schema_tier import TieredSchemaTier
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackDeadLetterReservationStatus(StrEnum):
    """Where a fallback dead letter reservation is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FallbackDeadLetterReservation:
    """A fallback dead letter reservation. Its code is unique within a tenant."""

    code: str
    label: str
    freshness_hours: int
    discount: float
    summary: str
    grace_days: int
    category: str
    contact_email: str
    amount: float
    margin: float
    description: str
    status: FallbackDeadLetterReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackDeadLetterReservationStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FallbackDeadLetterReservationStatus) -> bool:
        match self.status:
            case FallbackDeadLetterReservationStatus.OPEN:
                match next_:
                    case FallbackDeadLetterReservationStatus.ARCHIVED:
                        return True
                return False
            case FallbackDeadLetterReservationStatus.IN_REVIEW:
                match next_:
                    case FallbackDeadLetterReservationStatus.RESOLVED:
                        return True
                return False
            case FallbackDeadLetterReservationStatus.RESOLVED:
                return next_ == FallbackDeadLetterReservationStatus.REOPENED
            case FallbackDeadLetterReservationStatus.REOPENED:
                match next_:
                    case FallbackDeadLetterReservationStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackDeadLetterReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback dead letter reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'fallback dead letter reservation'} {self.code}"

    def weighted_volume(self) -> float:
        return round(self.amount * self.margin, 2)

    def copy(self) -> FallbackDeadLetterReservation:
        return FallbackDeadLetterReservation(
            code=self.code,
            label=self.label,
            freshness_hours=self.freshness_hours,
            discount=self.discount,
            summary=self.summary,
            grace_days=self.grace_days,
            category=self.category,
            contact_email=self.contact_email,
            amount=self.amount,
            margin=self.margin,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_fallback_dead_letter_reservation(code: str, label: str) -> FallbackDeadLetterReservation:
    """Starts a fallback dead letter reservation in status open."""
    return FallbackDeadLetterReservation(
        code=code,
        label=label,
        freshness_hours=0,
        discount=0.0,
        summary="",
        grace_days=0,
        category="",
        contact_email="",
        amount=0.0,
        margin=0.0,
        description="",
        status=FallbackDeadLetterReservationStatus.OPEN,
    )


class FallbackDeadLetterReservationRule(Protocol):
    """A rule a fallback dead letter reservation must pass. Check returns its problems, or none."""

    def check(self, item: FallbackDeadLetterReservation) -> list[str]: ...


@dataclass
class FallbackDeadLetterReservationLabelLengthRule:
    max_length: int

    def check(self, item: FallbackDeadLetterReservation) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackDeadLetterReservationRequiredSummaryRule:
    message: str

    def check(self, item: FallbackDeadLetterReservation) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackDeadLetterReservationRequiredCategoryRule:
    message: str

    def check(self, item: FallbackDeadLetterReservation) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackDeadLetterReservationCategoryLengthRule:
    max_length: int

    def check(self, item: FallbackDeadLetterReservation) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackDeadLetterReservationValidator:
    """Runs every rule of a fallback dead letter reservation."""

    rules: list[FallbackDeadLetterReservationRule]

    def validate(self, item: FallbackDeadLetterReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackDeadLetterReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackDeadLetterReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_dead_letter_reservation_validator() -> FallbackDeadLetterReservationValidator:
    return FallbackDeadLetterReservationValidator(
        rules=[FallbackDeadLetterReservationLabelLengthRule(max_length=1000), FallbackDeadLetterReservationRequiredSummaryRule(message="fallback dead letter reservation needs an entry"), FallbackDeadLetterReservationRequiredCategoryRule(message="fallback dead letter reservation needs a value"), FallbackDeadLetterReservationCategoryLengthRule(max_length=32)],
    )


class FallbackDeadLetterReservationStore(Protocol):
    """Keeps fallback dead letter reservations by code."""

    def find(self, code: str) -> FallbackDeadLetterReservation | None: ...

    def save(self, item: FallbackDeadLetterReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackDeadLetterReservation]: ...


@dataclass
class MemoryFallbackDeadLetterReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackDeadLetterReservation]
    order: list[str]

    def find(self, code: str) -> FallbackDeadLetterReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackDeadLetterReservation) -> None:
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

    def list(self) -> list[FallbackDeadLetterReservation]:
        out: list[FallbackDeadLetterReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_dead_letter_reservation_store() -> FallbackDeadLetterReservationStore:
    return MemoryFallbackDeadLetterReservationStore(items={}, order=[])


@dataclass
class CachedFallbackDeadLetterReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackDeadLetterReservationStore
    entries: dict[str, FallbackDeadLetterReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackDeadLetterReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackDeadLetterReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackDeadLetterReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackDeadLetterReservation]:
        return self.inner.list()


def new_cached_fallback_dead_letter_reservation_store(
    inner: MemoryFallbackDeadLetterReservationStore,
    ttl: int,
    clock: Clock,
) -> FallbackDeadLetterReservationStore:
    return CachedFallbackDeadLetterReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackDeadLetterReservationQuery:
    """Selects fallback dead letter reservations. Empty fields match all."""

    category: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackDeadLetterReservation) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackDeadLetterReservation]) -> list[FallbackDeadLetterReservation]:
        matched: list[FallbackDeadLetterReservation] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_dead_letter_reservations(
    store: FallbackDeadLetterReservationStore,
    query: FallbackDeadLetterReservationQuery,
) -> list[FallbackDeadLetterReservation]:
    return query.apply(store.list())


class FallbackDeadLetterReservationAdjuster(Protocol):
    """One step of the fallback dead letter reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackDeadLetterReservation, value: float) -> float: ...


@dataclass
class MinimumFallbackDeadLetterReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackDeadLetterReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredFallbackDeadLetterReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackDeadLetterReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CategoryFallbackDeadLetterReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: FallbackDeadLetterReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FallbackDeadLetterReservationEngine:
    """Runs the fallback dead letter reservation steps in order and keeps a trace of each."""

    steps: list[FallbackDeadLetterReservationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FallbackDeadLetterReservation) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackDeadLetterReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_fallback_dead_letter_reservation_engine() -> FallbackDeadLetterReservationEngine:
    return FallbackDeadLetterReservationEngine(
        steps=[MinimumFallbackDeadLetterReservationAdjuster(minimum=22.0), TieredFallbackDeadLetterReservationAdjuster(bounds=[3666.0, 5344.0], rates=[0.85, 1.08]), CategoryFallbackDeadLetterReservationAdjuster(factors={"east": 1.04})],
        trace=[],
        floor=0.2,
        ceiling=85892.1,
    )


@dataclass
class FallbackDeadLetterReservationReport:
    """Totals of fallback dead letter reservations by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_fallback_dead_letter_reservation_report(
    title: str,
    items: list[FallbackDeadLetterReservation],
    clock: Clock,
) -> FallbackDeadLetterReservationReport:
    groups: dict[str, list[FallbackDeadLetterReservation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackDeadLetterReservation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return FallbackDeadLetterReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackDeadLetterReservationManager:
    """Moves fallback dead letter reservations through their life cycle and keeps a journal of what it did."""

    store: FallbackDeadLetterReservationStore
    validator: FallbackDeadLetterReservationValidator
    clock: Clock
    journal: list[str]
    engine: FallbackDeadLetterReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback dead letter reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackDeadLetterReservationStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback dead letter reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackDeadLetterReservationStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback dead letter reservation {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_fallback_dead_letter_reservation_manager(
    store: FallbackDeadLetterReservationStore,
    clock: Clock,
) -> FallbackDeadLetterReservationManager:
    return FallbackDeadLetterReservationManager(
        store=store,
        validator=default_fallback_dead_letter_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_dead_letter_reservation_engine(),
    )


def fallback_dead_letter_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.96
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def fallback_dead_letter_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 32762.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 32762.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_tiered_schema_tiers_for_reservation(items: list[TieredSchemaTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_fallback_dead_letter_reservations_from_tier(
    items: list[TieredSchemaTier],
) -> list[FallbackDeadLetterReservation]:
    out: list[FallbackDeadLetterReservation] = []
    for item in items:
        derived = new_fallback_dead_letter_reservation(item.code + "-copy", item.label())
        out.append(derived)
    return out


def match_fallback_dead_letter_reservation(item: FallbackDeadLetterReservation) -> str:
    return schema_audit_bucket(item.weighted_volume())
