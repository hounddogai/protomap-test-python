"""Quarantine targets: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class QuarantineTargetStatus(StrEnum):
    """Where a quarantine target is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class QuarantineTarget:
    """The record of a quarantine target and its current status."""

    code: str
    title: str
    attributes: dict[str, str]
    active: bool
    budget: float
    external_ref: str
    visible: bool
    rate: float
    status: QuarantineTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineTargetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: QuarantineTargetStatus) -> bool:
        match self.status:
            case QuarantineTargetStatus.DRAFT:
                return next_ == QuarantineTargetStatus.CLOSED
            case QuarantineTargetStatus.PENDING:
                return next_ == QuarantineTargetStatus.ACTIVE or next_ == QuarantineTargetStatus.CLOSED
            case QuarantineTargetStatus.ACTIVE:
                return next_ == QuarantineTargetStatus.SUSPENDED or next_ == QuarantineTargetStatus.CLOSED
            case QuarantineTargetStatus.SUSPENDED:
                return next_ == QuarantineTargetStatus.CLOSED
        return False

    def move_to(self, next_: QuarantineTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'quarantine target'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_load(self) -> float:
        return round(self.budget * self.rate, 2)

    def copy(self) -> QuarantineTarget:
        return QuarantineTarget(
            code=self.code,
            title=self.title,
            attributes=self.attributes,
            active=self.active,
            budget=self.budget,
            external_ref=self.external_ref,
            visible=self.visible,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_quarantine_target(code: str, title: str) -> QuarantineTarget:
    """Starts a quarantine target in status draft."""
    return QuarantineTarget(
        code=code,
        title=title,
        attributes={},
        active=False,
        budget=0.0,
        external_ref="",
        visible=False,
        rate=0.0,
        status=QuarantineTargetStatus.DRAFT,
    )


class QuarantineTargetRule(Protocol):
    """A rule a quarantine target must pass. Check returns its problems, or none."""

    def check(self, item: QuarantineTarget) -> list[str]: ...


@dataclass
class QuarantineTargetRateRangeRule:
    min: float
    max: float

    def check(self, item: QuarantineTarget) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class QuarantineTargetRequiredExternalRefRule:
    message: str

    def check(self, item: QuarantineTarget) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineTargetRequiredTitleRule:
    message: str

    def check(self, item: QuarantineTarget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineTargetTitleLengthRule:
    max_length: int

    def check(self, item: QuarantineTarget) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineTargetValidator:
    """Runs every rule of a quarantine target."""

    rules: list[QuarantineTargetRule]

    def validate(self, item: QuarantineTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QuarantineTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantineTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_target_validator() -> QuarantineTargetValidator:
    return QuarantineTargetValidator(
        rules=[QuarantineTargetRateRangeRule(min=1.0, max=3651.1), QuarantineTargetRequiredExternalRefRule(message="quarantine target needs a value"), QuarantineTargetRequiredTitleRule(message="quarantine target needs an entry"), QuarantineTargetTitleLengthRule(max_length=120)],
    )


class QuarantineTargetStore(Protocol):
    """Keeps quarantine targets by code."""

    def find(self, code: str) -> QuarantineTarget | None: ...

    def save(self, item: QuarantineTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QuarantineTarget]: ...


@dataclass
class MemoryQuarantineTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QuarantineTarget]
    order: list[str]

    def find(self, code: str) -> QuarantineTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QuarantineTarget) -> None:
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

    def list(self) -> list[QuarantineTarget]:
        out: list[QuarantineTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_quarantine_target_store() -> QuarantineTargetStore:
    return MemoryQuarantineTargetStore(items={}, order=[])


@dataclass
class CachedQuarantineTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQuarantineTargetStore
    entries: dict[str, QuarantineTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QuarantineTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QuarantineTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QuarantineTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QuarantineTarget]:
        return self.inner.list()


def new_cached_quarantine_target_store(
    inner: MemoryQuarantineTargetStore,
    ttl: int,
    clock: Clock,
) -> QuarantineTargetStore:
    return CachedQuarantineTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QuarantineTargetQuery:
    """Selects quarantine targets. Empty fields match all."""

    title: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: QuarantineTarget) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QuarantineTarget]) -> list[QuarantineTarget]:
        matched: list[QuarantineTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_quarantine_targets(store: QuarantineTargetStore, query: QuarantineTargetQuery) -> list[QuarantineTarget]:
    return query.apply(store.list())


class QuarantineTargetModifier(Protocol):
    """One step of the quarantine target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QuarantineTarget, value: float) -> float: ...


@dataclass
class QuarantineTargetBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: QuarantineTarget, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class CapQuarantineTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QuarantineTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingQuarantineTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QuarantineTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredQuarantineTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QuarantineTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleQuarantineTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: QuarantineTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class QuarantineTargetEngine:
    """Runs the quarantine target steps in order and keeps a trace of each."""

    steps: list[QuarantineTargetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: QuarantineTarget) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QuarantineTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_quarantine_target_engine() -> QuarantineTargetEngine:
    return QuarantineTargetEngine(
        steps=[QuarantineTargetBudgetOffsetAdjuster(weight=0.42), CapQuarantineTargetAdjuster(cap=42283.0), RoundingQuarantineTargetAdjuster(step=0.5), TieredQuarantineTargetAdjuster(bounds=[1045.0, 3627.0, 7452.0, 8910.0], rates=[0.84, 1.02, 0.89, 0.95]), TitleQuarantineTargetAdjuster(factors={"north": 0.76})],
        trace=[],
        floor=3.5,
        ceiling=26821.8,
    )


@dataclass
class QuarantineTargetView:
    """How screens and exports show a quarantine target."""

    code: str
    title: str
    active_text: str
    budget: str
    external_ref: str
    visible_text: str
    rate_text: str
    status_label: str


def to_quarantine_target_view(item: QuarantineTarget) -> QuarantineTargetView:
    return QuarantineTargetView(
        code=item.code,
        title=item.title,
        active_text=f"{item.active}",
        budget=format(item.budget, ".2f"),
        external_ref=truncate(item.external_ref, 120),
        visible_text=f"{item.visible}",
        rate_text=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_quarantine_target_views(items: list[QuarantineTarget]) -> list[QuarantineTargetView]:
    views: list[QuarantineTargetView] = []
    for item in items:
        views.append(to_quarantine_target_view(item))
    return views


def sum_quarantine_target_view(view: QuarantineTargetView) -> float:
    parsed_budget = float(view.budget)
    parsed_rate = float(view.rate_text)
    return parsed_budget + parsed_rate


@dataclass
class QuarantineTargetCoordinator:
    """Moves quarantine targets through their life cycle and keeps a journal of what it did."""

    store: QuarantineTargetStore
    validator: QuarantineTargetValidator
    clock: Clock
    journal: list[str]
    engine: QuarantineTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine target {code} not found")
        self.validator.require_valid(item)
        item.move_to(QuarantineTargetStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QuarantineTargetStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine target {code} not found")
        result = self.engine.run(item)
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


def new_quarantine_target_coordinator(store: QuarantineTargetStore, clock: Clock) -> QuarantineTargetCoordinator:
    return QuarantineTargetCoordinator(
        store=store,
        validator=default_quarantine_target_validator(),
        clock=clock,
        journal=[],
        engine=default_quarantine_target_engine(),
    )


def quarantine_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.1
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_quarantine_target_code(code: str) -> str:
    """Puts a quarantine target code in its canonical QT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QT-"):
        return clean
    return f"QT-{clean.replace(' ', '-')}"


def merge_quarantine_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
