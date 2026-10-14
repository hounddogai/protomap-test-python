"""Default export rollups: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class DefaultExportRollupStatus(StrEnum):
    """Where a default export rollup is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DefaultExportRollup:
    """One default export rollup, with what the planners need to act on it."""

    code: str
    name: str
    column: str
    reviewer: str
    floor_value: float
    status: DefaultExportRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultExportRollupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DefaultExportRollupStatus) -> bool:
        match self.status:
            case DefaultExportRollupStatus.PLANNED:
                match next_:
                    case DefaultExportRollupStatus.SCHEDULED | DefaultExportRollupStatus.IN_PROGRESS:
                        return True
                return False
            case DefaultExportRollupStatus.SCHEDULED:
                match next_:
                    case DefaultExportRollupStatus.IN_PROGRESS | DefaultExportRollupStatus.CANCELLED:
                        return True
                return False
            case DefaultExportRollupStatus.IN_PROGRESS:
                return next_ == DefaultExportRollupStatus.COMPLETED or next_ == DefaultExportRollupStatus.CANCELLED
            case DefaultExportRollupStatus.COMPLETED:
                return next_ == DefaultExportRollupStatus.CANCELLED
        return False

    def move_to(self, next_: DefaultExportRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default export rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return self.floor_value

    def copy(self) -> DefaultExportRollup:
        return DefaultExportRollup(
            code=self.code,
            name=self.name,
            column=self.column,
            reviewer=self.reviewer,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_export_rollup(code: str, name: str) -> DefaultExportRollup:
    """Starts a default export rollup in status planned."""
    return DefaultExportRollup(
        code=code,
        name=name,
        column="",
        reviewer="",
        floor_value=0.0,
        status=DefaultExportRollupStatus.PLANNED,
    )


class DefaultExportRollupRule(Protocol):
    """A rule a default export rollup must pass. Check returns its problems, or none."""

    def check(self, item: DefaultExportRollup) -> list[str]: ...


@dataclass
class DefaultExportRollupRequiredNameRule:
    message: str

    def check(self, item: DefaultExportRollup) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultExportRollupRequiredColumnRule:
    message: str

    def check(self, item: DefaultExportRollup) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultExportRollupFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: DefaultExportRollup) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class DefaultExportRollupColumnLengthRule:
    max_length: int

    def check(self, item: DefaultExportRollup) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultExportRollupCodeLengthRule:
    max_length: int

    def check(self, item: DefaultExportRollup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultExportRollupValidator:
    """Runs every rule of a default export rollup."""

    rules: list[DefaultExportRollupRule]

    def validate(self, item: DefaultExportRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultExportRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultExportRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_export_rollup_validator() -> DefaultExportRollupValidator:
    return DefaultExportRollupValidator(
        rules=[DefaultExportRollupRequiredNameRule(message="default export rollup needs an entry"), DefaultExportRollupRequiredColumnRule(message="default export rollup needs a value"), DefaultExportRollupFloorValueRangeRule(min=9.8, max=770.0), DefaultExportRollupColumnLengthRule(max_length=86400), DefaultExportRollupCodeLengthRule(max_length=16)],
    )


class DefaultExportRollupStore(Protocol):
    """Keeps default export rollups by code."""

    def find(self, code: str) -> DefaultExportRollup | None: ...

    def save(self, item: DefaultExportRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultExportRollup]: ...


@dataclass
class MemoryDefaultExportRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultExportRollup]
    order: list[str]

    def find(self, code: str) -> DefaultExportRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultExportRollup) -> None:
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

    def list(self) -> list[DefaultExportRollup]:
        out: list[DefaultExportRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_export_rollup_store() -> DefaultExportRollupStore:
    return MemoryDefaultExportRollupStore(items={}, order=[])


@dataclass
class CachedDefaultExportRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultExportRollupStore
    entries: dict[str, DefaultExportRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultExportRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultExportRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultExportRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultExportRollup]:
        return self.inner.list()


def new_cached_default_export_rollup_store(
    inner: MemoryDefaultExportRollupStore,
    ttl: int,
    clock: Clock,
) -> DefaultExportRollupStore:
    return CachedDefaultExportRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultExportRollupQuery:
    """Selects default export rollups. Empty fields match all."""

    name: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultExportRollup) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultExportRollup]) -> list[DefaultExportRollup]:
        matched: list[DefaultExportRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_export_rollups(
    store: DefaultExportRollupStore,
    query: DefaultExportRollupQuery,
) -> list[DefaultExportRollup]:
    return query.apply(store.list())


@dataclass
class DefaultExportRollupView:
    """How screens and exports show a default export rollup."""

    code_text: str
    name: str
    column_text: str
    reviewer: str
    floor_value_text: str
    status_label: str


def to_default_export_rollup_view(item: DefaultExportRollup) -> DefaultExportRollupView:
    return DefaultExportRollupView(
        code_text=item.code,
        name=item.name,
        column_text=item.column,
        reviewer=item.reviewer,
        floor_value_text=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_default_export_rollup_views(items: list[DefaultExportRollup]) -> list[DefaultExportRollupView]:
    views: list[DefaultExportRollupView] = []
    for item in items:
        views.append(to_default_export_rollup_view(item))
    return views


def sum_default_export_rollup_view(view: DefaultExportRollupView) -> float:
    parsed_floor_value = float(view.floor_value_text)
    return parsed_floor_value


@dataclass
class DefaultExportRollupManager:
    """Moves default export rollups through their life cycle and keeps a journal of what it did."""

    store: DefaultExportRollupStore
    validator: DefaultExportRollupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default export rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultExportRollupStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default export rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultExportRollupStatus.CANCELLED)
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


def new_default_export_rollup_manager(store: DefaultExportRollupStore, clock: Clock) -> DefaultExportRollupManager:
    return DefaultExportRollupManager(
        store=store,
        validator=default_default_export_rollup_validator(),
        clock=clock,
        journal=[],
    )


def default_export_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.39
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_default_export_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
