"""Lenient variant reservations: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientVariantReservationStatus(StrEnum):
    """Where a lenient variant reservation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LenientVariantReservation:
    """The record of a lenient variant reservation and its current status."""

    code: str
    label: str
    created_at: int
    pinned: bool
    timezone: str
    cost: float
    discount: float
    owner_id: str
    category: str
    drift: float
    status: LenientVariantReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientVariantReservationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LenientVariantReservationStatus) -> bool:
        match self.status:
            case LenientVariantReservationStatus.CREATED:
                return next_ == LenientVariantReservationStatus.VALIDATED or next_ == LenientVariantReservationStatus.PUBLISHED
            case LenientVariantReservationStatus.VALIDATED:
                return next_ == LenientVariantReservationStatus.PUBLISHED or next_ == LenientVariantReservationStatus.RETIRED
            case LenientVariantReservationStatus.PUBLISHED:
                return next_ == LenientVariantReservationStatus.RETIRED
        return False

    def move_to(self, next_: LenientVariantReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient variant reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_load(self) -> float:
        return round(float(self.created_at) + self.drift, 2)

    def copy(self) -> LenientVariantReservation:
        return LenientVariantReservation(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            pinned=self.pinned,
            timezone=self.timezone,
            cost=self.cost,
            discount=self.discount,
            owner_id=self.owner_id,
            category=self.category,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_lenient_variant_reservation(code: str, label: str) -> LenientVariantReservation:
    """Starts a lenient variant reservation in status created."""
    return LenientVariantReservation(
        code=code,
        label=label,
        created_at=0,
        pinned=False,
        timezone="",
        cost=0.0,
        discount=0.0,
        owner_id="",
        category="",
        drift=0.0,
        status=LenientVariantReservationStatus.CREATED,
    )


class LenientVariantReservationRule(Protocol):
    """A rule a lenient variant reservation must pass. Check returns its problems, or none."""

    def check(self, item: LenientVariantReservation) -> list[str]: ...


@dataclass
class LenientVariantReservationCostRangeRule:
    min: float
    max: float

    def check(self, item: LenientVariantReservation) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class LenientVariantReservationCodeLengthRule:
    max_length: int

    def check(self, item: LenientVariantReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientVariantReservationRequiredTimezoneRule:
    message: str

    def check(self, item: LenientVariantReservation) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientVariantReservationCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: LenientVariantReservation) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientVariantReservationLabelLengthRule:
    max_length: int

    def check(self, item: LenientVariantReservation) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientVariantReservationPinnedGuardRule:
    limit: int

    def check(self, item: LenientVariantReservation) -> list[str]:
        if item.pinned and item.created_at > self.limit:
            return [f"created at {item.created_at} exceeds {self.limit} while pinned"]
        return []


@dataclass
class LenientVariantReservationValidator:
    """Runs every rule of a lenient variant reservation."""

    rules: list[LenientVariantReservationRule]

    def validate(self, item: LenientVariantReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientVariantReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientVariantReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_variant_reservation_validator() -> LenientVariantReservationValidator:
    return LenientVariantReservationValidator(
        rules=[LenientVariantReservationCostRangeRule(min=2.6, max=2830.4), LenientVariantReservationCodeLengthRule(max_length=80), LenientVariantReservationRequiredTimezoneRule(message="lenient variant reservation needs this field"), LenientVariantReservationCreatedAtRangeRule(min=16, max=32), LenientVariantReservationLabelLengthRule(max_length=32), LenientVariantReservationPinnedGuardRule(limit=255)],
    )


class LenientVariantReservationStore(Protocol):
    """Keeps lenient variant reservations by code."""

    def find(self, code: str) -> LenientVariantReservation | None: ...

    def save(self, item: LenientVariantReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientVariantReservation]: ...


@dataclass
class MemoryLenientVariantReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientVariantReservation]
    order: list[str]

    def find(self, code: str) -> LenientVariantReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientVariantReservation) -> None:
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

    def list(self) -> list[LenientVariantReservation]:
        out: list[LenientVariantReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_variant_reservation_store() -> LenientVariantReservationStore:
    return MemoryLenientVariantReservationStore(items={}, order=[])


@dataclass
class CachedLenientVariantReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientVariantReservationStore
    entries: dict[str, LenientVariantReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientVariantReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientVariantReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientVariantReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientVariantReservation]:
        return self.inner.list()


def new_cached_lenient_variant_reservation_store(
    inner: MemoryLenientVariantReservationStore,
    ttl: int,
    clock: Clock,
) -> LenientVariantReservationStore:
    return CachedLenientVariantReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientVariantReservationQuery:
    """Selects lenient variant reservations. Empty fields match all."""

    category: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientVariantReservation) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientVariantReservation]) -> list[LenientVariantReservation]:
        matched: list[LenientVariantReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_variant_reservations(
    store: LenientVariantReservationStore,
    query: LenientVariantReservationQuery,
) -> list[LenientVariantReservation]:
    return query.apply(store.list())


class LenientVariantReservationFactor(Protocol):
    """One step of the lenient variant reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientVariantReservation, value: float) -> float: ...


@dataclass
class CategoryLenientVariantReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: LenientVariantReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumLenientVariantReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientVariantReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentLenientVariantReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientVariantReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLenientVariantReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientVariantReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LenientVariantReservationEngine:
    """Runs the lenient variant reservation steps in order and keeps a trace of each."""

    steps: list[LenientVariantReservationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientVariantReservation) -> float:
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

    def evaluate_all(self, items: list[LenientVariantReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_variant_reservation_engine() -> LenientVariantReservationEngine:
    return LenientVariantReservationEngine(
        steps=[CategoryLenientVariantReservationAdjuster(factors={"north": 1.27}), MinimumLenientVariantReservationAdjuster(minimum=46.0), PercentLenientVariantReservationAdjuster(percent=21.3), CapLenientVariantReservationAdjuster(cap=25725.0)],
        trace=[],
        floor=2.1,
        ceiling=84025.0,
    )


@dataclass
class LenientVariantReservationView:
    """How screens and exports show a lenient variant reservation."""

    code_text: str
    label: str
    created_at_text: str
    pinned: str
    timezone: str
    cost: str
    discount: str
    owner_id: str
    category: str
    drift: str
    status_label: str


def to_lenient_variant_reservation_view(item: LenientVariantReservation) -> LenientVariantReservationView:
    return LenientVariantReservationView(
        code_text=item.code,
        label=item.label,
        created_at_text=str(item.created_at),
        pinned=f"{item.pinned}",
        timezone=item.timezone,
        cost=format(item.cost, ".2f"),
        discount=format(item.discount, ".2f"),
        owner_id=item.owner_id,
        category=item.category,
        drift=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_variant_reservation_views(
    items: list[LenientVariantReservation],
) -> list[LenientVariantReservationView]:
    views: list[LenientVariantReservationView] = []
    for item in items:
        views.append(to_lenient_variant_reservation_view(item))
    return views


def sum_lenient_variant_reservation_view(view: LenientVariantReservationView) -> float:
    parsed_created_at = int(view.created_at_text)
    parsed_cost = float(view.cost)
    parsed_discount = float(view.discount)
    return float(parsed_created_at) + parsed_cost + parsed_discount


@dataclass
class LenientVariantReservationReport:
    """Totals of lenient variant reservations by category."""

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


def build_lenient_variant_reservation_report(
    title: str,
    items: list[LenientVariantReservation],
    clock: Clock,
) -> LenientVariantReservationReport:
    groups: dict[str, list[LenientVariantReservation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientVariantReservation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return LenientVariantReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientVariantReservationManager:
    """Moves lenient variant reservations through their life cycle and keeps a journal of what it did."""

    store: LenientVariantReservationStore
    validator: LenientVariantReservationValidator
    clock: Clock
    journal: list[str]
    engine: LenientVariantReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient variant reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientVariantReservationStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient variant reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientVariantReservationStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient variant reservation {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_lenient_variant_reservation_manager(
    store: LenientVariantReservationStore,
    clock: Clock,
) -> LenientVariantReservationManager:
    return LenientVariantReservationManager(
        store=store,
        validator=default_lenient_variant_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_variant_reservation_engine(),
    )


def lenient_variant_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 12327.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 12327.0:
            break
        spent += amount
        accepted += 1
    return accepted


def lenient_variant_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
