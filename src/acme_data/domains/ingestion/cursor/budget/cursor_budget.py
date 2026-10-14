"""Cursor budgets: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class CursorBudgetStatus(StrEnum):
    """Where a cursor budget is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CursorBudget:
    """A cursor budget. Its code is unique within a tenant."""

    code: str
    name: str
    contact_email: str
    tags: list[str]
    dataset_id: str
    threshold: float
    amount: float
    status: CursorBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorBudgetStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CursorBudgetStatus) -> bool:
        match self.status:
            case CursorBudgetStatus.REQUESTED:
                return next_ == CursorBudgetStatus.GRANTED or next_ == CursorBudgetStatus.EXPIRED
            case CursorBudgetStatus.GRANTED:
                return next_ == CursorBudgetStatus.REVOKED or next_ == CursorBudgetStatus.EXPIRED
            case CursorBudgetStatus.REVOKED:
                return next_ == CursorBudgetStatus.EXPIRED
        return False

    def move_to(self, next_: CursorBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_volume(self) -> float:
        return round(self.amount * self.threshold, 2)

    def copy(self) -> CursorBudget:
        return CursorBudget(
            code=self.code,
            name=self.name,
            contact_email=self.contact_email,
            tags=self.tags,
            dataset_id=self.dataset_id,
            threshold=self.threshold,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_cursor_budget(code: str, name: str) -> CursorBudget:
    """Starts a cursor budget in status requested."""
    return CursorBudget(
        code=code,
        name=name,
        contact_email="",
        tags=[],
        dataset_id="",
        threshold=0.0,
        amount=0.0,
        status=CursorBudgetStatus.REQUESTED,
    )


class CursorBudgetRule(Protocol):
    """A rule a cursor budget must pass. Check returns its problems, or none."""

    def check(self, item: CursorBudget) -> list[str]: ...


@dataclass
class CursorBudgetRequiredCodeRule:
    message: str

    def check(self, item: CursorBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorBudgetRequiredContactEmailRule:
    message: str

    def check(self, item: CursorBudget) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorBudgetRequiredDatasetIdRule:
    message: str

    def check(self, item: CursorBudget) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorBudgetNameLengthRule:
    max_length: int

    def check(self, item: CursorBudget) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorBudgetAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CursorBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class CursorBudgetValidator:
    """Runs every rule of a cursor budget."""

    rules: list[CursorBudgetRule]

    def validate(self, item: CursorBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CursorBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_budget_validator() -> CursorBudgetValidator:
    return CursorBudgetValidator(
        rules=[CursorBudgetRequiredCodeRule(message="cursor budget needs this field"), CursorBudgetRequiredContactEmailRule(message="cursor budget needs this field"), CursorBudgetRequiredDatasetIdRule(message="cursor budget needs an entry"), CursorBudgetNameLengthRule(max_length=32), CursorBudgetAllowedCodeRule(allowed=["manual", "capped", "regional"])],
    )


class CursorBudgetStore(Protocol):
    """Keeps cursor budgets by code."""

    def find(self, code: str) -> CursorBudget | None: ...

    def save(self, item: CursorBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CursorBudget]: ...


@dataclass
class MemoryCursorBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CursorBudget]
    order: list[str]

    def find(self, code: str) -> CursorBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CursorBudget) -> None:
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

    def list(self) -> list[CursorBudget]:
        out: list[CursorBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cursor_budget_store() -> CursorBudgetStore:
    return MemoryCursorBudgetStore(items={}, order=[])


@dataclass
class CachedCursorBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCursorBudgetStore
    entries: dict[str, CursorBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CursorBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CursorBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CursorBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CursorBudget]:
        return self.inner.list()


def new_cached_cursor_budget_store(inner: MemoryCursorBudgetStore, ttl: int, clock: Clock) -> CursorBudgetStore:
    return CachedCursorBudgetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CursorBudgetQuery:
    """Selects cursor budgets. Empty fields match all."""

    name: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: CursorBudget) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CursorBudget]) -> list[CursorBudget]:
        matched: list[CursorBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cursor_budgets(store: CursorBudgetStore, query: CursorBudgetQuery) -> list[CursorBudget]:
    return query.apply(store.list())


class CursorBudgetFactor(Protocol):
    """One step of the cursor budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CursorBudget, value: float) -> float: ...


@dataclass
class TieredCursorBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CursorBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedCursorBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CursorBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapCursorBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CursorBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CursorBudgetThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: CursorBudget, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class MinimumCursorBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CursorBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentCursorBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CursorBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CursorBudgetEngine:
    """Runs the cursor budget steps in order and keeps a trace of each."""

    steps: list[CursorBudgetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CursorBudget) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[CursorBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_cursor_budget_engine(flags: Registry) -> CursorBudgetEngine:
    return CursorBudgetEngine(
        steps=[TieredCursorBudgetAdjuster(bounds=[420.0, 1454.0, 2297.0, 8071.0], rates=[1.06, 0.86, 1.09, 1.08]), FlaggedCursorBudgetAdjuster(flags=flags, flag="cursor-budget-rolling", percent=7.3), CapCursorBudgetAdjuster(cap=22366.0), CursorBudgetThresholdOffsetAdjuster(weight=1.8), MinimumCursorBudgetAdjuster(minimum=24.3), PercentCursorBudgetAdjuster(percent=-9.9)],
        trace=[],
        floor=1.6,
        ceiling=69376.6,
    )


@dataclass
class CursorBudgetManager:
    """Moves cursor budgets through their life cycle and keeps a journal of what it did."""

    store: CursorBudgetStore
    validator: CursorBudgetValidator
    clock: Clock
    journal: list[str]
    engine: CursorBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(CursorBudgetStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CursorBudgetStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor budget {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_cursor_budget_manager(store: CursorBudgetStore, clock: Clock, flags: Registry) -> CursorBudgetManager:
    return CursorBudgetManager(
        store=store,
        validator=default_cursor_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_cursor_budget_engine(flags),
    )


def cursor_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def cursor_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400
