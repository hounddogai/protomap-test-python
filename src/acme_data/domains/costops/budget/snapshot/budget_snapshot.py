"""Budget snapshots: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class BudgetSnapshotStatus(StrEnum):
    """Where a budget snapshot is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class BudgetSnapshot:
    """A budget snapshot. Its code is unique within a tenant."""

    code: str
    label: str
    segment: str
    description: str
    column: str
    limit: int
    phone: str
    quantity: int
    active: bool
    score: float
    status: BudgetSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetSnapshotStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: BudgetSnapshotStatus) -> bool:
        match self.status:
            case BudgetSnapshotStatus.NEW:
                match next_:
                    case BudgetSnapshotStatus.DONE | BudgetSnapshotStatus.FAILED:
                        return True
                return False
            case BudgetSnapshotStatus.QUEUED:
                match next_:
                    case BudgetSnapshotStatus.DONE | BudgetSnapshotStatus.FAILED:
                        return True
                return False
            case BudgetSnapshotStatus.RUNNING:
                return next_ == BudgetSnapshotStatus.DONE or next_ == BudgetSnapshotStatus.FAILED
            case BudgetSnapshotStatus.DONE:
                match next_:
                    case BudgetSnapshotStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: BudgetSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_value(self) -> float:
        return round(self.score - float(self.quantity), 2)

    def copy(self) -> BudgetSnapshot:
        return BudgetSnapshot(
            code=self.code,
            label=self.label,
            segment=self.segment,
            description=self.description,
            column=self.column,
            limit=self.limit,
            phone=self.phone,
            quantity=self.quantity,
            active=self.active,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_budget_snapshot(code: str, label: str) -> BudgetSnapshot:
    """Starts a budget snapshot in status new."""
    return BudgetSnapshot(
        code=code,
        label=label,
        segment="",
        description="",
        column="",
        limit=0,
        phone="",
        quantity=0,
        active=False,
        score=0.0,
        status=BudgetSnapshotStatus.NEW,
    )


class BudgetSnapshotRule(Protocol):
    """A rule a budget snapshot must pass. Check returns its problems, or none."""

    def check(self, item: BudgetSnapshot) -> list[str]: ...


@dataclass
class BudgetSnapshotLabelLengthRule:
    max_length: int

    def check(self, item: BudgetSnapshot) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetSnapshotDescriptionLengthRule:
    max_length: int

    def check(self, item: BudgetSnapshot) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetSnapshotRequiredSegmentRule:
    message: str

    def check(self, item: BudgetSnapshot) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetSnapshotRequiredCodeRule:
    message: str

    def check(self, item: BudgetSnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetSnapshotQuantityRangeRule:
    min: int
    max: int

    def check(self, item: BudgetSnapshot) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BudgetSnapshotValidator:
    """Runs every rule of a budget snapshot."""

    rules: list[BudgetSnapshotRule]

    def validate(self, item: BudgetSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BudgetSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BudgetSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_budget_snapshot_validator() -> BudgetSnapshotValidator:
    return BudgetSnapshotValidator(
        rules=[BudgetSnapshotLabelLengthRule(max_length=64), BudgetSnapshotDescriptionLengthRule(max_length=32), BudgetSnapshotRequiredSegmentRule(message="budget snapshot needs an entry"), BudgetSnapshotRequiredCodeRule(message="budget snapshot needs a value"), BudgetSnapshotQuantityRangeRule(min=32, max=1000)],
    )


class BudgetSnapshotStore(Protocol):
    """Keeps budget snapshots by code."""

    def find(self, code: str) -> BudgetSnapshot | None: ...

    def save(self, item: BudgetSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BudgetSnapshot]: ...


@dataclass
class MemoryBudgetSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BudgetSnapshot]
    order: list[str]

    def find(self, code: str) -> BudgetSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BudgetSnapshot) -> None:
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

    def list(self) -> list[BudgetSnapshot]:
        out: list[BudgetSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_budget_snapshot_store() -> BudgetSnapshotStore:
    return MemoryBudgetSnapshotStore(items={}, order=[])


@dataclass
class CachedBudgetSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBudgetSnapshotStore
    entries: dict[str, BudgetSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BudgetSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BudgetSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BudgetSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BudgetSnapshot]:
        return self.inner.list()


def new_cached_budget_snapshot_store(
    inner: MemoryBudgetSnapshotStore,
    ttl: int,
    clock: Clock,
) -> BudgetSnapshotStore:
    return CachedBudgetSnapshotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BudgetSnapshotQuery:
    """Selects budget snapshots. Empty fields match all."""

    segment: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: BudgetSnapshot) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BudgetSnapshot]) -> list[BudgetSnapshot]:
        matched: list[BudgetSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_budget_snapshots(store: BudgetSnapshotStore, query: BudgetSnapshotQuery) -> list[BudgetSnapshot]:
    return query.apply(store.list())


@dataclass
class BudgetSnapshotView:
    """How screens and exports show a budget snapshot."""

    code_text: str
    label: str
    segment: str
    description: str
    column: str
    limit: str
    phone_text: str
    quantity_text: str
    active: str
    score: str
    status_label: str


def to_budget_snapshot_view(item: BudgetSnapshot) -> BudgetSnapshotView:
    return BudgetSnapshotView(
        code_text=item.code,
        label=truncate(item.label, 80),
        segment=truncate(item.segment, 80),
        description=truncate(item.description, 120),
        column=truncate(item.column, 64),
        limit=str(item.limit),
        phone_text=item.phone,
        quantity_text=str(item.quantity),
        active=f"{item.active}",
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_budget_snapshot_views(items: list[BudgetSnapshot]) -> list[BudgetSnapshotView]:
    views: list[BudgetSnapshotView] = []
    for item in items:
        views.append(to_budget_snapshot_view(item))
    return views


def sum_budget_snapshot_view(view: BudgetSnapshotView) -> float:
    parsed_limit = int(view.limit)
    parsed_quantity = int(view.quantity_text)
    parsed_score = float(view.score)
    return float(parsed_limit) + float(parsed_quantity) + parsed_score


def budget_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 59821.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 59821.0:
            break
        spent += amount
        accepted += 1
    return accepted


def budget_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
