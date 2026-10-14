"""Storage tier windows: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class StorageTierWindowStatus(StrEnum):
    """Where a storage tier window is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StorageTierWindow:
    """A storage tier window. Its code is unique within a tenant."""

    code: str
    name: str
    amount: float
    dataset_id: str
    currency: str
    margin: float
    status: StorageTierWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierWindowStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StorageTierWindowStatus) -> bool:
        match self.status:
            case StorageTierWindowStatus.PLANNED:
                match next_:
                    case StorageTierWindowStatus.SCHEDULED:
                        return True
                return False
            case StorageTierWindowStatus.SCHEDULED:
                return next_ == StorageTierWindowStatus.CANCELLED
            case StorageTierWindowStatus.IN_PROGRESS:
                return next_ == StorageTierWindowStatus.COMPLETED or next_ == StorageTierWindowStatus.CANCELLED
            case StorageTierWindowStatus.COMPLETED:
                return next_ == StorageTierWindowStatus.CANCELLED
        return False

    def move_to(self, next_: StorageTierWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_total(self) -> float:
        return round(self.margin + self.amount, 2)

    def copy(self) -> StorageTierWindow:
        return StorageTierWindow(
            code=self.code,
            name=self.name,
            amount=self.amount,
            dataset_id=self.dataset_id,
            currency=self.currency,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_storage_tier_window(code: str, name: str) -> StorageTierWindow:
    """Starts a storage tier window in status planned."""
    return StorageTierWindow(
        code=code,
        name=name,
        amount=0.0,
        dataset_id="",
        currency="",
        margin=0.0,
        status=StorageTierWindowStatus.PLANNED,
    )


class StorageTierWindowRule(Protocol):
    """A rule a storage tier window must pass. Check returns its problems, or none."""

    def check(self, item: StorageTierWindow) -> list[str]: ...


@dataclass
class StorageTierWindowCodePrefixRule:
    prefix: str

    def check(self, item: StorageTierWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StorageTierWindowRequiredCodeRule:
    message: str

    def check(self, item: StorageTierWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierWindowRequiredDatasetIdRule:
    message: str

    def check(self, item: StorageTierWindow) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierWindowValidator:
    """Runs every rule of a storage tier window."""

    rules: list[StorageTierWindowRule]

    def validate(self, item: StorageTierWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StorageTierWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StorageTierWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_storage_tier_window_validator() -> StorageTierWindowValidator:
    return StorageTierWindowValidator(
        rules=[StorageTierWindowCodePrefixRule(prefix="X"), StorageTierWindowRequiredCodeRule(message="storage tier window needs a value"), StorageTierWindowRequiredDatasetIdRule(message="storage tier window needs this field")],
    )


class StorageTierWindowStore(Protocol):
    """Keeps storage tier windows by code."""

    def find(self, code: str) -> StorageTierWindow | None: ...

    def save(self, item: StorageTierWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StorageTierWindow]: ...


@dataclass
class MemoryStorageTierWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StorageTierWindow]
    order: list[str]

    def find(self, code: str) -> StorageTierWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StorageTierWindow) -> None:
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

    def list(self) -> list[StorageTierWindow]:
        out: list[StorageTierWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_storage_tier_window_store() -> StorageTierWindowStore:
    return MemoryStorageTierWindowStore(items={}, order=[])


@dataclass
class CachedStorageTierWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStorageTierWindowStore
    entries: dict[str, StorageTierWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StorageTierWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StorageTierWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StorageTierWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StorageTierWindow]:
        return self.inner.list()


def new_cached_storage_tier_window_store(
    inner: MemoryStorageTierWindowStore,
    ttl: int,
    clock: Clock,
) -> StorageTierWindowStore:
    return CachedStorageTierWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StorageTierWindowQuery:
    """Selects storage tier windows. Empty fields match all."""

    name: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: StorageTierWindow) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StorageTierWindow]) -> list[StorageTierWindow]:
        matched: list[StorageTierWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_storage_tier_windows(
    store: StorageTierWindowStore,
    query: StorageTierWindowQuery,
) -> list[StorageTierWindow]:
    return query.apply(store.list())


@dataclass
class StorageTierWindowView:
    """How screens and exports show a storage tier window."""

    code: str
    name_text: str
    amount_text: str
    dataset_id: str
    currency: str
    margin: str
    status_label: str


def to_storage_tier_window_view(item: StorageTierWindow) -> StorageTierWindowView:
    return StorageTierWindowView(
        code=truncate(item.code, 80),
        name_text=truncate(item.name, 120),
        amount_text=format(item.amount, ".2f"),
        dataset_id=truncate(item.dataset_id, 120),
        currency=item.currency,
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_storage_tier_window_views(items: list[StorageTierWindow]) -> list[StorageTierWindowView]:
    views: list[StorageTierWindowView] = []
    for item in items:
        views.append(to_storage_tier_window_view(item))
    return views


def sum_storage_tier_window_view(view: StorageTierWindowView) -> float:
    parsed_amount = float(view.amount_text)
    parsed_margin = float(view.margin)
    return parsed_amount + parsed_margin


@dataclass
class StorageTierWindowManager:
    """Moves storage tier windows through their life cycle and keeps a journal of what it did."""

    store: StorageTierWindowStore
    validator: StorageTierWindowValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"storage tier window {code} not found")
        self.validator.require_valid(item)
        item.move_to(StorageTierWindowStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"storage tier window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StorageTierWindowStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_storage_tier_window_manager(store: StorageTierWindowStore, clock: Clock) -> StorageTierWindowManager:
    return StorageTierWindowManager(
        store=store,
        validator=default_storage_tier_window_validator(),
        clock=clock,
        journal=[],
    )


def classify_storage_tier_window(score: float) -> str:
    """Names the band a storage tier window score falls in."""
    if score < 65.8:
        return "watch"
    if score < 88.2:
        return "medium"
    return "minimal"


def storage_tier_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.63
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def storage_tier_window_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def storage_tier_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 90631.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 90631.0:
            break
        spent += amount
        accepted += 1
    return accepted
