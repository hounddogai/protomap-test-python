"""Measure budgets: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class MeasureBudgetStatus(StrEnum):
    """Where a measure budget is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class MeasureBudget:
    """A measure budget as the measure team keeps it."""

    code: str
    label: str
    phone: str
    tags: list[str]
    model_id: str
    locale: str
    quantity: int
    status: MeasureBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureBudgetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: MeasureBudgetStatus) -> bool:
        match self.status:
            case MeasureBudgetStatus.NEW:
                match next_:
                    case MeasureBudgetStatus.FAILED:
                        return True
                return False
            case MeasureBudgetStatus.QUEUED:
                match next_:
                    case MeasureBudgetStatus.RUNNING | MeasureBudgetStatus.DONE:
                        return True
                return False
            case MeasureBudgetStatus.RUNNING:
                return next_ == MeasureBudgetStatus.DONE or next_ == MeasureBudgetStatus.FAILED
            case MeasureBudgetStatus.DONE:
                return next_ == MeasureBudgetStatus.FAILED
        return False

    def move_to(self, next_: MeasureBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> MeasureBudget:
        return MeasureBudget(
            code=self.code,
            label=self.label,
            phone=self.phone,
            tags=self.tags,
            model_id=self.model_id,
            locale=self.locale,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_measure_budget(code: str, label: str) -> MeasureBudget:
    """Starts a measure budget in status new."""
    return MeasureBudget(
        code=code,
        label=label,
        phone="",
        tags=[],
        model_id="",
        locale="",
        quantity=0,
        status=MeasureBudgetStatus.NEW,
    )


class MeasureBudgetRule(Protocol):
    """A rule a measure budget must pass. Check returns its problems, or none."""

    def check(self, item: MeasureBudget) -> list[str]: ...


@dataclass
class MeasureBudgetModelIdLengthRule:
    max_length: int

    def check(self, item: MeasureBudget) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureBudgetRequiredLabelRule:
    message: str

    def check(self, item: MeasureBudget) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureBudgetLabelLengthRule:
    max_length: int

    def check(self, item: MeasureBudget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureBudgetRequiredCodeRule:
    message: str

    def check(self, item: MeasureBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureBudgetValidator:
    """Runs every rule of a measure budget."""

    rules: list[MeasureBudgetRule]

    def validate(self, item: MeasureBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MeasureBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_budget_validator() -> MeasureBudgetValidator:
    return MeasureBudgetValidator(
        rules=[MeasureBudgetModelIdLengthRule(max_length=120), MeasureBudgetRequiredLabelRule(message="measure budget needs this field"), MeasureBudgetLabelLengthRule(max_length=32), MeasureBudgetRequiredCodeRule(message="measure budget needs a value")],
    )


class MeasureBudgetStore(Protocol):
    """Keeps measure budgets by code."""

    def find(self, code: str) -> MeasureBudget | None: ...

    def save(self, item: MeasureBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MeasureBudget]: ...


@dataclass
class MemoryMeasureBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MeasureBudget]
    order: list[str]

    def find(self, code: str) -> MeasureBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MeasureBudget) -> None:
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

    def list(self) -> list[MeasureBudget]:
        out: list[MeasureBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_measure_budget_store() -> MeasureBudgetStore:
    return MemoryMeasureBudgetStore(items={}, order=[])


@dataclass
class CachedMeasureBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMeasureBudgetStore
    entries: dict[str, MeasureBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MeasureBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MeasureBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MeasureBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MeasureBudget]:
        return self.inner.list()


def new_cached_measure_budget_store(inner: MemoryMeasureBudgetStore, ttl: int, clock: Clock) -> MeasureBudgetStore:
    return CachedMeasureBudgetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MeasureBudgetQuery:
    """Selects measure budgets. Empty fields match all."""

    locale: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: MeasureBudget) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MeasureBudget]) -> list[MeasureBudget]:
        matched: list[MeasureBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_measure_budgets(store: MeasureBudgetStore, query: MeasureBudgetQuery) -> list[MeasureBudget]:
    return query.apply(store.list())


@dataclass
class MeasureBudgetManager:
    """Moves measure budgets through their life cycle and keeps a journal of what it did."""

    store: MeasureBudgetStore
    validator: MeasureBudgetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(MeasureBudgetStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MeasureBudgetStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_measure_budget_manager(store: MeasureBudgetStore, clock: Clock) -> MeasureBudgetManager:
    return MeasureBudgetManager(store=store, validator=default_measure_budget_validator(), clock=clock, journal=[])


def measure_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 7883.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 7883.0:
            break
        spent += amount
        accepted += 1
    return accepted


def measure_budget_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_measure_budget(score: float) -> str:
    """Names the band a measure budget score falls in."""
    if score < 7.7:
        return "minimal"
    if score < 40.8:
        return "low"
    if score < 47.3:
        return "medium"
    if score < 68.1:
        return "critical"
    return "high"


def measure_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.74
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
