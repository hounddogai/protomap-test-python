"""Steward overrides: the record, its validation rules, stores, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.term_estimate.glossary_term_entry import (
    GlossaryTermEntry,
    normalize_glossary_term_entry_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class StewardOverrideStatus(StrEnum):
    """Where a steward override is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class StewardOverride:
    """A steward override as the steward team keeps it."""

    code: str
    name: str
    category: str
    archived: bool
    sequence: int
    timezone: str
    country: str
    unit: str
    status: StewardOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardOverrideStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: StewardOverrideStatus) -> bool:
        match self.status:
            case StewardOverrideStatus.REQUESTED:
                return next_ == StewardOverrideStatus.GRANTED
            case StewardOverrideStatus.GRANTED:
                return next_ == StewardOverrideStatus.REVOKED or next_ == StewardOverrideStatus.EXPIRED
            case StewardOverrideStatus.REVOKED:
                match next_:
                    case StewardOverrideStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StewardOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return float(self.sequence)

    def copy(self) -> StewardOverride:
        return StewardOverride(
            code=self.code,
            name=self.name,
            category=self.category,
            archived=self.archived,
            sequence=self.sequence,
            timezone=self.timezone,
            country=self.country,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_steward_override(code: str, name: str) -> StewardOverride:
    """Starts a steward override in status requested."""
    return StewardOverride(
        code=code,
        name=name,
        category="",
        archived=False,
        sequence=0,
        timezone="",
        country="",
        unit="",
        status=StewardOverrideStatus.REQUESTED,
    )


class StewardOverrideRule(Protocol):
    """A rule a steward override must pass. Check returns its problems, or none."""

    def check(self, item: StewardOverride) -> list[str]: ...


@dataclass
class StewardOverrideRequiredNameRule:
    message: str

    def check(self, item: StewardOverride) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardOverrideRequiredCodeRule:
    message: str

    def check(self, item: StewardOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardOverrideRequiredCategoryRule:
    message: str

    def check(self, item: StewardOverride) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardOverrideCategoryLengthRule:
    max_length: int

    def check(self, item: StewardOverride) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardOverrideValidator:
    """Runs every rule of a steward override."""

    rules: list[StewardOverrideRule]

    def validate(self, item: StewardOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StewardOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_override_validator() -> StewardOverrideValidator:
    return StewardOverrideValidator(
        rules=[StewardOverrideRequiredNameRule(message="steward override needs an entry"), StewardOverrideRequiredCodeRule(message="steward override needs an entry"), StewardOverrideRequiredCategoryRule(message="steward override needs a value"), StewardOverrideCategoryLengthRule(max_length=16)],
    )


class StewardOverrideStore(Protocol):
    """Keeps steward overrides by code."""

    def find(self, code: str) -> StewardOverride | None: ...

    def save(self, item: StewardOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StewardOverride]: ...


@dataclass
class MemoryStewardOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StewardOverride]
    order: list[str]

    def find(self, code: str) -> StewardOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StewardOverride) -> None:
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

    def list(self) -> list[StewardOverride]:
        out: list[StewardOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_steward_override_store() -> StewardOverrideStore:
    return MemoryStewardOverrideStore(items={}, order=[])


@dataclass
class CachedStewardOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStewardOverrideStore
    entries: dict[str, StewardOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StewardOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StewardOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StewardOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StewardOverride]:
        return self.inner.list()


def new_cached_steward_override_store(
    inner: MemoryStewardOverrideStore,
    ttl: int,
    clock: Clock,
) -> StewardOverrideStore:
    return CachedStewardOverrideStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StewardOverrideQuery:
    """Selects steward overrides. Empty fields match all."""

    category: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: StewardOverride) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StewardOverride]) -> list[StewardOverride]:
        matched: list[StewardOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_steward_overrides(store: StewardOverrideStore, query: StewardOverrideQuery) -> list[StewardOverride]:
    return query.apply(store.list())


class StewardOverrideModifier(Protocol):
    """One step of the steward override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StewardOverride, value: float) -> float: ...


@dataclass
class RoundingStewardOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StewardOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapStewardOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StewardOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumStewardOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StewardOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class StewardOverrideSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: StewardOverride, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class CategoryStewardOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: StewardOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StewardOverrideEngine:
    """Runs the steward override steps in order and keeps a trace of each."""

    steps: list[StewardOverrideModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StewardOverride) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[StewardOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_steward_override_engine() -> StewardOverrideEngine:
    return StewardOverrideEngine(
        steps=[RoundingStewardOverrideAdjuster(step=0.1), CapStewardOverrideAdjuster(cap=42990.0), MinimumStewardOverrideAdjuster(minimum=29.2), StewardOverrideSequenceOffsetAdjuster(weight=0.81), CategoryStewardOverrideAdjuster(factors={"west": 1.05, "south": 0.87, "online": 0.88})],
        trace=[],
        floor=1.4,
        ceiling=58603.8,
    )


def steward_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 77151.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 77151.0:
            break
        spent += amount
        accepted += 1
    return accepted


def steward_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.81
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_glossary_term_entries_for_override(items: list[GlossaryTermEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_steward_overrides_from_entry(items: list[GlossaryTermEntry]) -> list[StewardOverride]:
    out: list[StewardOverride] = []
    for item in items:
        derived = new_steward_override(item.code + "-copy", item.label())
        out.append(derived)
    return out


def score_steward_override(item: StewardOverride) -> str:
    return normalize_glossary_term_entry_code(item.code)
