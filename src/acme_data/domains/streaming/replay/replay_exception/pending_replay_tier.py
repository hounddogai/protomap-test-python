"""Pending replay tiers: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class PendingReplayTierStatus(StrEnum):
    """Where a pending replay tier is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingReplayTier:
    """A pending replay tier as the replay team keeps it."""

    code: str
    label: str
    row_count: int
    amount: float
    schema_version: int
    budget: float
    sample_rate: float
    grace_days: int
    segment: str
    status: PendingReplayTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingReplayTierStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingReplayTierStatus) -> bool:
        match self.status:
            case PendingReplayTierStatus.DRAFT:
                return next_ == PendingReplayTierStatus.PENDING or next_ == PendingReplayTierStatus.CLOSED
            case PendingReplayTierStatus.PENDING:
                match next_:
                    case PendingReplayTierStatus.SUSPENDED | PendingReplayTierStatus.CLOSED:
                        return True
                return False
            case PendingReplayTierStatus.ACTIVE:
                return next_ == PendingReplayTierStatus.SUSPENDED
            case PendingReplayTierStatus.SUSPENDED:
                match next_:
                    case PendingReplayTierStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingReplayTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending replay tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'pending replay tier'} {self.code}"

    def effective_load(self) -> float:
        return round(self.amount - float(self.grace_days), 2)

    def copy(self) -> PendingReplayTier:
        return PendingReplayTier(
            code=self.code,
            label=self.label,
            row_count=self.row_count,
            amount=self.amount,
            schema_version=self.schema_version,
            budget=self.budget,
            sample_rate=self.sample_rate,
            grace_days=self.grace_days,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_pending_replay_tier(code: str, label: str) -> PendingReplayTier:
    """Starts a pending replay tier in status draft."""
    return PendingReplayTier(
        code=code,
        label=label,
        row_count=0,
        amount=0.0,
        schema_version=0,
        budget=0.0,
        sample_rate=0.0,
        grace_days=0,
        segment="",
        status=PendingReplayTierStatus.DRAFT,
    )


class PendingReplayTierRule(Protocol):
    """A rule a pending replay tier must pass. Check returns its problems, or none."""

    def check(self, item: PendingReplayTier) -> list[str]: ...


@dataclass
class PendingReplayTierLabelLengthRule:
    max_length: int

    def check(self, item: PendingReplayTier) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingReplayTierBudgetRangeRule:
    min: float
    max: float

    def check(self, item: PendingReplayTier) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingReplayTierRequiredLabelRule:
    message: str

    def check(self, item: PendingReplayTier) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingReplayTierValidator:
    """Runs every rule of a pending replay tier."""

    rules: list[PendingReplayTierRule]

    def validate(self, item: PendingReplayTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingReplayTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingReplayTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_replay_tier_validator() -> PendingReplayTierValidator:
    return PendingReplayTierValidator(
        rules=[PendingReplayTierLabelLengthRule(max_length=3600), PendingReplayTierBudgetRangeRule(min=9.7, max=245.9), PendingReplayTierRequiredLabelRule(message="pending replay tier needs this field")],
    )


class PendingReplayTierStore(Protocol):
    """Keeps pending replay tiers by code."""

    def find(self, code: str) -> PendingReplayTier | None: ...

    def save(self, item: PendingReplayTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingReplayTier]: ...


@dataclass
class MemoryPendingReplayTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingReplayTier]
    order: list[str]

    def find(self, code: str) -> PendingReplayTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingReplayTier) -> None:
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

    def list(self) -> list[PendingReplayTier]:
        out: list[PendingReplayTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_replay_tier_store() -> PendingReplayTierStore:
    return MemoryPendingReplayTierStore(items={}, order=[])


@dataclass
class CachedPendingReplayTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingReplayTierStore
    entries: dict[str, PendingReplayTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingReplayTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingReplayTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingReplayTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingReplayTier]:
        return self.inner.list()


def new_cached_pending_replay_tier_store(
    inner: MemoryPendingReplayTierStore,
    ttl: int,
    clock: Clock,
) -> PendingReplayTierStore:
    return CachedPendingReplayTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PendingReplayTierQuery:
    """Selects pending replay tiers. Empty fields match all."""

    segment: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingReplayTier) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingReplayTier]) -> list[PendingReplayTier]:
        matched: list[PendingReplayTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_replay_tiers(
    store: PendingReplayTierStore,
    query: PendingReplayTierQuery,
) -> list[PendingReplayTier]:
    return query.apply(store.list())


class PendingReplayTierModifier(Protocol):
    """One step of the pending replay tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingReplayTier, value: float) -> float: ...


@dataclass
class RoundingPendingReplayTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingReplayTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SegmentPendingReplayTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: PendingReplayTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapPendingReplayTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingReplayTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredPendingReplayTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingReplayTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PendingReplayTierAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: PendingReplayTier, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class MinimumPendingReplayTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingReplayTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PendingReplayTierEngine:
    """Runs the pending replay tier steps in order and keeps a trace of each."""

    steps: list[PendingReplayTierModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingReplayTier) -> float:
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

    def evaluate_all(self, items: list[PendingReplayTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_replay_tier_engine() -> PendingReplayTierEngine:
    return PendingReplayTierEngine(
        steps=[RoundingPendingReplayTierAdjuster(step=0.5), SegmentPendingReplayTierAdjuster(factors={"north": 1.31, "west": 1.0}), CapPendingReplayTierAdjuster(cap=27491.0), TieredPendingReplayTierAdjuster(bounds=[1739.0, 1959.0, 2756.0, 5794.0], rates=[0.89, 1.1, 0.87, 1.07]), PendingReplayTierAmountOffsetAdjuster(weight=0.63), MinimumPendingReplayTierAdjuster(minimum=43.7)],
        trace=[],
        floor=2.3,
        ceiling=85534.8,
    )


@dataclass
class PendingReplayTierView:
    """How screens and exports show a pending replay tier."""

    code_text: str
    label: str
    row_count: str
    amount: str
    schema_version: str
    budget: str
    sample_rate: str
    grace_days: str
    segment: str
    status_label: str


def to_pending_replay_tier_view(item: PendingReplayTier) -> PendingReplayTierView:
    return PendingReplayTierView(
        code_text=item.code,
        label=item.label,
        row_count=str(item.row_count),
        amount=format(item.amount, ".2f"),
        schema_version=str(item.schema_version),
        budget=format(item.budget, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        grace_days=str(item.grace_days),
        segment=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_pending_replay_tier_views(items: list[PendingReplayTier]) -> list[PendingReplayTierView]:
    views: list[PendingReplayTierView] = []
    for item in items:
        views.append(to_pending_replay_tier_view(item))
    return views


def sum_pending_replay_tier_view(view: PendingReplayTierView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_amount = float(view.amount)
    parsed_schema_version = int(view.schema_version)
    return float(parsed_row_count) + parsed_amount + float(parsed_schema_version)


@dataclass
class PendingReplayTierService:
    """Moves pending replay tiers through their life cycle and keeps a journal of what it did."""

    store: PendingReplayTierStore
    validator: PendingReplayTierValidator
    clock: Clock
    journal: list[str]
    engine: PendingReplayTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending replay tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingReplayTierStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending replay tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingReplayTierStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending replay tier {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_pending_replay_tier_service(store: PendingReplayTierStore, clock: Clock) -> PendingReplayTierService:
    return PendingReplayTierService(
        store=store,
        validator=default_pending_replay_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_replay_tier_engine(),
    )


def classify_pending_replay_tier(score: float) -> str:
    """Names the band a pending replay tier score falls in."""
    if score < 56.7:
        return "watch"
    if score < 60.8:
        return "critical"
    if score < 91.6:
        return "medium"
    if score < 98.6:
        return "elevated"
    return "minimal"


def merge_pending_replay_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def pending_replay_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
