"""Strict cell run batches: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class StrictCellRunBatchStatus(StrEnum):
    """Where a strict cell run batch is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StrictCellRunBatch:
    """A strict cell run batch as the cell run team keeps it."""

    code: str
    label: str
    column: str
    feature_name: str
    minimum: float
    discount: float
    sequence: int
    status: StrictCellRunBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictCellRunBatchStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StrictCellRunBatchStatus) -> bool:
        match self.status:
            case StrictCellRunBatchStatus.IDLE:
                match next_:
                    case StrictCellRunBatchStatus.DRAINING | StrictCellRunBatchStatus.STOPPED:
                        return True
                return False
            case StrictCellRunBatchStatus.WARMING:
                match next_:
                    case StrictCellRunBatchStatus.READY | StrictCellRunBatchStatus.DRAINING:
                        return True
                return False
            case StrictCellRunBatchStatus.READY:
                return next_ == StrictCellRunBatchStatus.STOPPED
            case StrictCellRunBatchStatus.DRAINING:
                match next_:
                    case StrictCellRunBatchStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictCellRunBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict cell run batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_total(self) -> float:
        return round(self.discount * self.minimum, 2)

    def copy(self) -> StrictCellRunBatch:
        return StrictCellRunBatch(
            code=self.code,
            label=self.label,
            column=self.column,
            feature_name=self.feature_name,
            minimum=self.minimum,
            discount=self.discount,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_strict_cell_run_batch(code: str, label: str) -> StrictCellRunBatch:
    """Starts a strict cell run batch in status idle."""
    return StrictCellRunBatch(
        code=code,
        label=label,
        column="",
        feature_name="",
        minimum=0.0,
        discount=0.0,
        sequence=0,
        status=StrictCellRunBatchStatus.IDLE,
    )


class StrictCellRunBatchRule(Protocol):
    """A rule a strict cell run batch must pass. Check returns its problems, or none."""

    def check(self, item: StrictCellRunBatch) -> list[str]: ...


@dataclass
class StrictCellRunBatchRequiredCodeRule:
    message: str

    def check(self, item: StrictCellRunBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictCellRunBatchLabelLengthRule:
    max_length: int

    def check(self, item: StrictCellRunBatch) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictCellRunBatchAllowedFeatureNameRule:
    allowed: list[str]

    def check(self, item: StrictCellRunBatch) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.feature_name) in self.allowed:
            return [f"feature name {item.feature_name} is above maximum"]
        return []


@dataclass
class StrictCellRunBatchMinimumRangeRule:
    min: float
    max: float

    def check(self, item: StrictCellRunBatch) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictCellRunBatchColumnLengthRule:
    max_length: int

    def check(self, item: StrictCellRunBatch) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictCellRunBatchRequiredFeatureNameRule:
    message: str

    def check(self, item: StrictCellRunBatch) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictCellRunBatchValidator:
    """Runs every rule of a strict cell run batch."""

    rules: list[StrictCellRunBatchRule]

    def validate(self, item: StrictCellRunBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictCellRunBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictCellRunBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_cell_run_batch_validator() -> StrictCellRunBatchValidator:
    return StrictCellRunBatchValidator(
        rules=[StrictCellRunBatchRequiredCodeRule(message="strict cell run batch needs an entry"), StrictCellRunBatchLabelLengthRule(max_length=16), StrictCellRunBatchAllowedFeatureNameRule(allowed=["scheduled", "rolling"]), StrictCellRunBatchMinimumRangeRule(min=8.9, max=2810.8), StrictCellRunBatchColumnLengthRule(max_length=1000), StrictCellRunBatchRequiredFeatureNameRule(message="strict cell run batch needs a value")],
    )


class StrictCellRunBatchStore(Protocol):
    """Keeps strict cell run batches by code."""

    def find(self, code: str) -> StrictCellRunBatch | None: ...

    def save(self, item: StrictCellRunBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictCellRunBatch]: ...


@dataclass
class MemoryStrictCellRunBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictCellRunBatch]
    order: list[str]

    def find(self, code: str) -> StrictCellRunBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictCellRunBatch) -> None:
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

    def list(self) -> list[StrictCellRunBatch]:
        out: list[StrictCellRunBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_cell_run_batch_store() -> StrictCellRunBatchStore:
    return MemoryStrictCellRunBatchStore(items={}, order=[])


@dataclass
class CachedStrictCellRunBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictCellRunBatchStore
    entries: dict[str, StrictCellRunBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictCellRunBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictCellRunBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictCellRunBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictCellRunBatch]:
        return self.inner.list()


def new_cached_strict_cell_run_batch_store(
    inner: MemoryStrictCellRunBatchStore,
    ttl: int,
    clock: Clock,
) -> StrictCellRunBatchStore:
    return CachedStrictCellRunBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictCellRunBatchQuery:
    """Selects strict cell run batches. Empty fields match all."""

    label: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictCellRunBatch) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictCellRunBatch]) -> list[StrictCellRunBatch]:
        matched: list[StrictCellRunBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_cell_run_batches(
    store: StrictCellRunBatchStore,
    query: StrictCellRunBatchQuery,
) -> list[StrictCellRunBatch]:
    return query.apply(store.list())


@dataclass
class StrictCellRunBatchView:
    """How screens and exports show a strict cell run batch."""

    code: str
    label: str
    column_text: str
    feature_name: str
    minimum: str
    discount: str
    sequence: str
    status_label: str


def to_strict_cell_run_batch_view(item: StrictCellRunBatch) -> StrictCellRunBatchView:
    return StrictCellRunBatchView(
        code=item.code,
        label=item.label,
        column_text=item.column,
        feature_name=item.feature_name,
        minimum=format(item.minimum, ".2f"),
        discount=format(item.discount, ".2f"),
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_strict_cell_run_batch_views(items: list[StrictCellRunBatch]) -> list[StrictCellRunBatchView]:
    views: list[StrictCellRunBatchView] = []
    for item in items:
        views.append(to_strict_cell_run_batch_view(item))
    return views


def sum_strict_cell_run_batch_view(view: StrictCellRunBatchView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_discount = float(view.discount)
    parsed_sequence = int(view.sequence)
    return parsed_minimum + parsed_discount + float(parsed_sequence)


@dataclass
class StrictCellRunBatchDesk:
    """Moves strict cell run batches through their life cycle and keeps a journal of what it did."""

    store: StrictCellRunBatchStore
    validator: StrictCellRunBatchValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict cell run batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictCellRunBatchStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict cell run batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictCellRunBatchStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_strict_cell_run_batch_desk(store: StrictCellRunBatchStore, clock: Clock) -> StrictCellRunBatchDesk:
    return StrictCellRunBatchDesk(
        store=store,
        validator=default_strict_cell_run_batch_validator(),
        clock=clock,
        journal=[],
    )


def normalize_strict_cell_run_batch_code(code: str) -> str:
    """Puts a strict cell run batch code in its canonical SCRB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCRB-"):
        return clean
    return f"SCRB-{clean.replace(' ', '-')}"


def merge_strict_cell_run_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def strict_cell_run_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.27
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
