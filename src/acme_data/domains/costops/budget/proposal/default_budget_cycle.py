"""Default budget cycles: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class DefaultBudgetCycleStatus(StrEnum):
    """Where a default budget cycle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DefaultBudgetCycle:
    """One default budget cycle, with what the planners need to act on it."""

    code: str
    name: str
    notes: str
    quantity: int
    window_days: int
    watermark: int
    status: DefaultBudgetCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultBudgetCycleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultBudgetCycleStatus) -> bool:
        match self.status:
            case DefaultBudgetCycleStatus.CREATED:
                return next_ == DefaultBudgetCycleStatus.VALIDATED
            case DefaultBudgetCycleStatus.VALIDATED:
                match next_:
                    case DefaultBudgetCycleStatus.PUBLISHED:
                        return True
                return False
            case DefaultBudgetCycleStatus.PUBLISHED:
                return next_ == DefaultBudgetCycleStatus.RETIRED
        return False

    def move_to(self, next_: DefaultBudgetCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default budget cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_volume(self) -> float:
        return round(float(self.watermark) + float(self.window_days), 2)

    def copy(self) -> DefaultBudgetCycle:
        return DefaultBudgetCycle(
            code=self.code,
            name=self.name,
            notes=self.notes,
            quantity=self.quantity,
            window_days=self.window_days,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_budget_cycle(code: str, name: str) -> DefaultBudgetCycle:
    """Starts a default budget cycle in status created."""
    return DefaultBudgetCycle(
        code=code,
        name=name,
        notes="",
        quantity=0,
        window_days=0,
        watermark=0,
        status=DefaultBudgetCycleStatus.CREATED,
    )


class DefaultBudgetCycleRule(Protocol):
    """A rule a default budget cycle must pass. Check returns its problems, or none."""

    def check(self, item: DefaultBudgetCycle) -> list[str]: ...


@dataclass
class DefaultBudgetCycleNameLengthRule:
    max_length: int

    def check(self, item: DefaultBudgetCycle) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultBudgetCycleQuantityRangeRule:
    min: int
    max: int

    def check(self, item: DefaultBudgetCycle) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class DefaultBudgetCycleRequiredNotesRule:
    message: str

    def check(self, item: DefaultBudgetCycle) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultBudgetCycleCodeLengthRule:
    max_length: int

    def check(self, item: DefaultBudgetCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultBudgetCycleAllowedNameRule:
    allowed: list[str]

    def check(self, item: DefaultBudgetCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is stale"]
        return []


@dataclass
class DefaultBudgetCycleRequiredCodeRule:
    message: str

    def check(self, item: DefaultBudgetCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultBudgetCycleValidator:
    """Runs every rule of a default budget cycle."""

    rules: list[DefaultBudgetCycleRule]

    def validate(self, item: DefaultBudgetCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultBudgetCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultBudgetCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_budget_cycle_validator() -> DefaultBudgetCycleValidator:
    return DefaultBudgetCycleValidator(
        rules=[DefaultBudgetCycleNameLengthRule(max_length=120), DefaultBudgetCycleQuantityRangeRule(min=80, max=86400), DefaultBudgetCycleRequiredNotesRule(message="default budget cycle needs this field"), DefaultBudgetCycleCodeLengthRule(max_length=3600), DefaultBudgetCycleAllowedNameRule(allowed=[]), DefaultBudgetCycleRequiredCodeRule(message="default budget cycle needs a value")],
    )


class DefaultBudgetCycleStore(Protocol):
    """Keeps default budget cycles by code."""

    def find(self, code: str) -> DefaultBudgetCycle | None: ...

    def save(self, item: DefaultBudgetCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultBudgetCycle]: ...


@dataclass
class MemoryDefaultBudgetCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultBudgetCycle]
    order: list[str]

    def find(self, code: str) -> DefaultBudgetCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultBudgetCycle) -> None:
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

    def list(self) -> list[DefaultBudgetCycle]:
        out: list[DefaultBudgetCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_budget_cycle_store() -> DefaultBudgetCycleStore:
    return MemoryDefaultBudgetCycleStore(items={}, order=[])


@dataclass
class CachedDefaultBudgetCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultBudgetCycleStore
    entries: dict[str, DefaultBudgetCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultBudgetCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultBudgetCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultBudgetCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultBudgetCycle]:
        return self.inner.list()


def new_cached_default_budget_cycle_store(
    inner: MemoryDefaultBudgetCycleStore,
    ttl: int,
    clock: Clock,
) -> DefaultBudgetCycleStore:
    return CachedDefaultBudgetCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultBudgetCycleQuery:
    """Selects default budget cycles. Empty fields match all."""

    name: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultBudgetCycle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultBudgetCycle]) -> list[DefaultBudgetCycle]:
        matched: list[DefaultBudgetCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_budget_cycles(
    store: DefaultBudgetCycleStore,
    query: DefaultBudgetCycleQuery,
) -> list[DefaultBudgetCycle]:
    return query.apply(store.list())


def classify_default_budget_cycle(score: float) -> str:
    """Names the band a default budget cycle score falls in."""
    if score < 40.5:
        return "critical"
    if score < 50.3:
        return "ok"
    if score < 64.1:
        return "elevated"
    if score < 88.1:
        return "minimal"
    return "watch"


def default_budget_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def default_budget_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def default_budget_cycle_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
