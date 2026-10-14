"""Budget mappings: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class BudgetMappingStatus(StrEnum):
    """Where a budget mapping is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BudgetMapping:
    """The record of a budget mapping and its current status."""

    code: str
    name: str
    amount: float
    owner_id: str
    capacity: int
    ratio: float
    version: int
    category: str
    status: BudgetMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetMappingStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BudgetMappingStatus) -> bool:
        match self.status:
            case BudgetMappingStatus.DRAFT:
                return next_ == BudgetMappingStatus.PENDING or next_ == BudgetMappingStatus.ACTIVE
            case BudgetMappingStatus.PENDING:
                match next_:
                    case BudgetMappingStatus.ACTIVE | BudgetMappingStatus.SUSPENDED:
                        return True
                return False
            case BudgetMappingStatus.ACTIVE:
                return next_ == BudgetMappingStatus.SUSPENDED
            case BudgetMappingStatus.SUSPENDED:
                match next_:
                    case BudgetMappingStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: BudgetMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_load(self) -> float:
        return round(float(self.capacity) - self.ratio, 2)

    def copy(self) -> BudgetMapping:
        return BudgetMapping(
            code=self.code,
            name=self.name,
            amount=self.amount,
            owner_id=self.owner_id,
            capacity=self.capacity,
            ratio=self.ratio,
            version=self.version,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_budget_mapping(code: str, name: str) -> BudgetMapping:
    """Starts a budget mapping in status draft."""
    return BudgetMapping(
        code=code,
        name=name,
        amount=0.0,
        owner_id="",
        capacity=0,
        ratio=0.0,
        version=0,
        category="",
        status=BudgetMappingStatus.DRAFT,
    )


class BudgetMappingRule(Protocol):
    """A rule a budget mapping must pass. Check returns its problems, or none."""

    def check(self, item: BudgetMapping) -> list[str]: ...


@dataclass
class BudgetMappingNameLengthRule:
    max_length: int

    def check(self, item: BudgetMapping) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetMappingRequiredCategoryRule:
    message: str

    def check(self, item: BudgetMapping) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetMappingRequiredCodeRule:
    message: str

    def check(self, item: BudgetMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetMappingRequiredNameRule:
    message: str

    def check(self, item: BudgetMapping) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetMappingAmountRangeRule:
    min: float
    max: float

    def check(self, item: BudgetMapping) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class BudgetMappingValidator:
    """Runs every rule of a budget mapping."""

    rules: list[BudgetMappingRule]

    def validate(self, item: BudgetMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BudgetMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BudgetMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_budget_mapping_validator() -> BudgetMappingValidator:
    return BudgetMappingValidator(
        rules=[BudgetMappingNameLengthRule(max_length=80), BudgetMappingRequiredCategoryRule(message="budget mapping needs a value"), BudgetMappingRequiredCodeRule(message="budget mapping needs a value"), BudgetMappingRequiredNameRule(message="budget mapping needs this field"), BudgetMappingAmountRangeRule(min=1.0, max=3985.7)],
    )


class BudgetMappingStore(Protocol):
    """Keeps budget mappings by code."""

    def find(self, code: str) -> BudgetMapping | None: ...

    def save(self, item: BudgetMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BudgetMapping]: ...


@dataclass
class MemoryBudgetMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BudgetMapping]
    order: list[str]

    def find(self, code: str) -> BudgetMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BudgetMapping) -> None:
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

    def list(self) -> list[BudgetMapping]:
        out: list[BudgetMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_budget_mapping_store() -> BudgetMappingStore:
    return MemoryBudgetMappingStore(items={}, order=[])


@dataclass
class CachedBudgetMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBudgetMappingStore
    entries: dict[str, BudgetMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BudgetMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BudgetMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BudgetMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BudgetMapping]:
        return self.inner.list()


def new_cached_budget_mapping_store(inner: MemoryBudgetMappingStore, ttl: int, clock: Clock) -> BudgetMappingStore:
    return CachedBudgetMappingStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BudgetMappingQuery:
    """Selects budget mappings. Empty fields match all."""

    category: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: BudgetMapping) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BudgetMapping]) -> list[BudgetMapping]:
        matched: list[BudgetMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_budget_mappings(store: BudgetMappingStore, query: BudgetMappingQuery) -> list[BudgetMapping]:
    return query.apply(store.list())


class BudgetMappingAdjuster(Protocol):
    """One step of the budget mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BudgetMapping, value: float) -> float: ...


@dataclass
class CapBudgetMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BudgetMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentBudgetMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BudgetMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedBudgetMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BudgetMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BudgetMappingEngine:
    """Runs the budget mapping steps in order and keeps a trace of each."""

    steps: list[BudgetMappingAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BudgetMapping) -> float:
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

    def evaluate_all(self, items: list[BudgetMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_budget_mapping_engine(flags: Registry) -> BudgetMappingEngine:
    return BudgetMappingEngine(
        steps=[CapBudgetMappingAdjuster(cap=23036.0), PercentBudgetMappingAdjuster(percent=2.2), FlaggedBudgetMappingAdjuster(flags=flags, flag="budget-mapping-fallback", percent=0.0)],
        trace=[],
        floor=1.3,
        ceiling=26869.3,
    )


@dataclass
class BudgetMappingView:
    """How screens and exports show a budget mapping."""

    code: str
    name: str
    amount_text: str
    owner_id: str
    capacity: str
    ratio_text: str
    version: str
    category_text: str
    status_label: str


def to_budget_mapping_view(item: BudgetMapping) -> BudgetMappingView:
    return BudgetMappingView(
        code=truncate(item.code, 40),
        name=item.name,
        amount_text=format(item.amount, ".2f"),
        owner_id=item.owner_id,
        capacity=str(item.capacity),
        ratio_text=format(item.ratio, ".2f"),
        version=str(item.version),
        category_text=item.category,
        status_label=f"{item.status}".upper(),
    )


def to_budget_mapping_views(items: list[BudgetMapping]) -> list[BudgetMappingView]:
    views: list[BudgetMappingView] = []
    for item in items:
        views.append(to_budget_mapping_view(item))
    return views


def sum_budget_mapping_view(view: BudgetMappingView) -> float:
    parsed_amount = float(view.amount_text)
    parsed_capacity = int(view.capacity)
    parsed_ratio = float(view.ratio_text)
    return parsed_amount + float(parsed_capacity) + parsed_ratio


@dataclass
class BudgetMappingService:
    """Moves budget mappings through their life cycle and keeps a journal of what it did."""

    store: BudgetMappingStore
    validator: BudgetMappingValidator
    clock: Clock
    journal: list[str]
    engine: BudgetMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(BudgetMappingStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BudgetMappingStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget mapping {code} not found")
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


def new_budget_mapping_service(store: BudgetMappingStore, clock: Clock, flags: Registry) -> BudgetMappingService:
    return BudgetMappingService(
        store=store,
        validator=default_budget_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_budget_mapping_engine(flags),
    )


def merge_budget_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_budget_mapping(score: float) -> str:
    """Names the band a budget mapping score falls in."""
    if score < 8.0:
        return "watch"
    if score < 90.5:
        return "critical"
    return "medium"


def budget_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.71
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
