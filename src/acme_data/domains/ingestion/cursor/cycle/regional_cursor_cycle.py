"""Regional cursor cycles: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class RegionalCursorCycleStatus(StrEnum):
    """Where a regional cursor cycle is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RegionalCursorCycle:
    """One regional cursor cycle, with what the planners need to act on it."""

    code: str
    title: str
    quantity: int
    budget: float
    null_ratio: float
    status: RegionalCursorCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalCursorCycleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RegionalCursorCycleStatus) -> bool:
        match self.status:
            case RegionalCursorCycleStatus.PLANNED:
                return next_ == RegionalCursorCycleStatus.IN_PROGRESS
            case RegionalCursorCycleStatus.SCHEDULED:
                return next_ == RegionalCursorCycleStatus.IN_PROGRESS or next_ == RegionalCursorCycleStatus.CANCELLED
            case RegionalCursorCycleStatus.IN_PROGRESS:
                return next_ == RegionalCursorCycleStatus.CANCELLED
            case RegionalCursorCycleStatus.COMPLETED:
                match next_:
                    case RegionalCursorCycleStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalCursorCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional cursor cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'regional cursor cycle'} {self.code}"

    def effective_value(self) -> float:
        return round(self.null_ratio + float(self.quantity), 2)

    def copy(self) -> RegionalCursorCycle:
        return RegionalCursorCycle(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            budget=self.budget,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_regional_cursor_cycle(code: str, title: str) -> RegionalCursorCycle:
    """Starts a regional cursor cycle in status planned."""
    return RegionalCursorCycle(
        code=code,
        title=title,
        quantity=0,
        budget=0.0,
        null_ratio=0.0,
        status=RegionalCursorCycleStatus.PLANNED,
    )


class RegionalCursorCycleRule(Protocol):
    """A rule a regional cursor cycle must pass. Check returns its problems, or none."""

    def check(self, item: RegionalCursorCycle) -> list[str]: ...


@dataclass
class RegionalCursorCycleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RegionalCursorCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class RegionalCursorCycleCodePrefixRule:
    prefix: str

    def check(self, item: RegionalCursorCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalCursorCycleRequiredCodeRule:
    message: str

    def check(self, item: RegionalCursorCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalCursorCycleBudgetRangeRule:
    min: float
    max: float

    def check(self, item: RegionalCursorCycle) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class RegionalCursorCycleTitleLengthRule:
    max_length: int

    def check(self, item: RegionalCursorCycle) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalCursorCycleRequiredTitleRule:
    message: str

    def check(self, item: RegionalCursorCycle) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalCursorCycleValidator:
    """Runs every rule of a regional cursor cycle."""

    rules: list[RegionalCursorCycleRule]

    def validate(self, item: RegionalCursorCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalCursorCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalCursorCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_cursor_cycle_validator() -> RegionalCursorCycleValidator:
    return RegionalCursorCycleValidator(
        rules=[RegionalCursorCycleAllowedCodeRule(allowed=["legacy", "tiered", "seasonal"]), RegionalCursorCycleCodePrefixRule(prefix="Q"), RegionalCursorCycleRequiredCodeRule(message="regional cursor cycle needs this field"), RegionalCursorCycleBudgetRangeRule(min=8.0, max=2049.6), RegionalCursorCycleTitleLengthRule(max_length=32), RegionalCursorCycleRequiredTitleRule(message="regional cursor cycle needs an entry")],
    )


class RegionalCursorCycleStore(Protocol):
    """Keeps regional cursor cycles by code."""

    def find(self, code: str) -> RegionalCursorCycle | None: ...

    def save(self, item: RegionalCursorCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalCursorCycle]: ...


@dataclass
class MemoryRegionalCursorCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalCursorCycle]
    order: list[str]

    def find(self, code: str) -> RegionalCursorCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalCursorCycle) -> None:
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

    def list(self) -> list[RegionalCursorCycle]:
        out: list[RegionalCursorCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_cursor_cycle_store() -> RegionalCursorCycleStore:
    return MemoryRegionalCursorCycleStore(items={}, order=[])


@dataclass
class CachedRegionalCursorCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalCursorCycleStore
    entries: dict[str, RegionalCursorCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalCursorCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalCursorCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalCursorCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalCursorCycle]:
        return self.inner.list()


def new_cached_regional_cursor_cycle_store(
    inner: MemoryRegionalCursorCycleStore,
    ttl: int,
    clock: Clock,
) -> RegionalCursorCycleStore:
    return CachedRegionalCursorCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalCursorCycleQuery:
    """Selects regional cursor cycles. Empty fields match all."""

    title: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalCursorCycle) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalCursorCycle]) -> list[RegionalCursorCycle]:
        matched: list[RegionalCursorCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_cursor_cycles(
    store: RegionalCursorCycleStore,
    query: RegionalCursorCycleQuery,
) -> list[RegionalCursorCycle]:
    return query.apply(store.list())


@dataclass
class RegionalCursorCycleView:
    """How screens and exports show a regional cursor cycle."""

    code: str
    title: str
    quantity: str
    budget: str
    null_ratio_text: str
    status_label: str


def to_regional_cursor_cycle_view(item: RegionalCursorCycle) -> RegionalCursorCycleView:
    return RegionalCursorCycleView(
        code=item.code,
        title=item.title,
        quantity=str(item.quantity),
        budget=format(item.budget, ".2f"),
        null_ratio_text=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_cursor_cycle_views(items: list[RegionalCursorCycle]) -> list[RegionalCursorCycleView]:
    views: list[RegionalCursorCycleView] = []
    for item in items:
        views.append(to_regional_cursor_cycle_view(item))
    return views


def sum_regional_cursor_cycle_view(view: RegionalCursorCycleView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_budget = float(view.budget)
    parsed_null_ratio = float(view.null_ratio_text)
    return float(parsed_quantity) + parsed_budget + parsed_null_ratio


def regional_cursor_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 81972.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 81972.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_regional_cursor_cycle(score: float) -> str:
    """Names the band a regional cursor cycle score falls in."""
    if score < 20.9:
        return "critical"
    if score < 33.2:
        return "minimal"
    if score < 34.9:
        return "medium"
    if score < 94.5:
        return "high"
    return "ok"
