"""Notebook mappings: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class NotebookMappingStatus(StrEnum):
    """Where a notebook mapping is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class NotebookMapping:
    """A notebook mapping. Its code is unique within a tenant."""

    code: str
    name: str
    feature_name: str
    row_count: int
    bytes_scanned: int
    column: str
    expires_at: int
    sample_rate: float
    threshold: float
    schema_version: int
    status: NotebookMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookMappingStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: NotebookMappingStatus) -> bool:
        match self.status:
            case NotebookMappingStatus.NEW:
                match next_:
                    case NotebookMappingStatus.RUNNING:
                        return True
                return False
            case NotebookMappingStatus.QUEUED:
                return next_ == NotebookMappingStatus.RUNNING or next_ == NotebookMappingStatus.FAILED
            case NotebookMappingStatus.RUNNING:
                match next_:
                    case NotebookMappingStatus.DONE | NotebookMappingStatus.FAILED:
                        return True
                return False
            case NotebookMappingStatus.DONE:
                return next_ == NotebookMappingStatus.FAILED
        return False

    def move_to(self, next_: NotebookMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_volume(self) -> float:
        return round(float(self.schema_version) * float(self.bytes_scanned), 2)

    def copy(self) -> NotebookMapping:
        return NotebookMapping(
            code=self.code,
            name=self.name,
            feature_name=self.feature_name,
            row_count=self.row_count,
            bytes_scanned=self.bytes_scanned,
            column=self.column,
            expires_at=self.expires_at,
            sample_rate=self.sample_rate,
            threshold=self.threshold,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_notebook_mapping(code: str, name: str) -> NotebookMapping:
    """Starts a notebook mapping in status new."""
    return NotebookMapping(
        code=code,
        name=name,
        feature_name="",
        row_count=0,
        bytes_scanned=0,
        column="",
        expires_at=0,
        sample_rate=0.0,
        threshold=0.0,
        schema_version=0,
        status=NotebookMappingStatus.NEW,
    )


class NotebookMappingRule(Protocol):
    """A rule a notebook mapping must pass. Check returns its problems, or none."""

    def check(self, item: NotebookMapping) -> list[str]: ...


@dataclass
class NotebookMappingCodePrefixRule:
    prefix: str

    def check(self, item: NotebookMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class NotebookMappingRequiredNameRule:
    message: str

    def check(self, item: NotebookMapping) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookMappingSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: NotebookMapping) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class NotebookMappingFeatureNameLengthRule:
    max_length: int

    def check(self, item: NotebookMapping) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookMappingRequiredFeatureNameRule:
    message: str

    def check(self, item: NotebookMapping) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookMappingColumnLengthRule:
    max_length: int

    def check(self, item: NotebookMapping) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookMappingValidator:
    """Runs every rule of a notebook mapping."""

    rules: list[NotebookMappingRule]

    def validate(self, item: NotebookMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: NotebookMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_mapping_validator() -> NotebookMappingValidator:
    return NotebookMappingValidator(
        rules=[NotebookMappingCodePrefixRule(prefix="Q"), NotebookMappingRequiredNameRule(message="notebook mapping needs a value"), NotebookMappingSampleRateRangeRule(min=7.9, max=4579.3), NotebookMappingFeatureNameLengthRule(max_length=64), NotebookMappingRequiredFeatureNameRule(message="notebook mapping needs an entry"), NotebookMappingColumnLengthRule(max_length=255)],
    )


class NotebookMappingStore(Protocol):
    """Keeps notebook mappings by code."""

    def find(self, code: str) -> NotebookMapping | None: ...

    def save(self, item: NotebookMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookMapping]: ...


@dataclass
class MemoryNotebookMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookMapping]
    order: list[str]

    def find(self, code: str) -> NotebookMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookMapping) -> None:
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

    def list(self) -> list[NotebookMapping]:
        out: list[NotebookMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_mapping_store() -> NotebookMappingStore:
    return MemoryNotebookMappingStore(items={}, order=[])


@dataclass
class CachedNotebookMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookMappingStore
    entries: dict[str, NotebookMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookMapping]:
        return self.inner.list()


def new_cached_notebook_mapping_store(
    inner: MemoryNotebookMappingStore,
    ttl: int,
    clock: Clock,
) -> NotebookMappingStore:
    return CachedNotebookMappingStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class NotebookMappingQuery:
    """Selects notebook mappings. Empty fields match all."""

    name: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookMapping) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookMapping]) -> list[NotebookMapping]:
        matched: list[NotebookMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_mappings(store: NotebookMappingStore, query: NotebookMappingQuery) -> list[NotebookMapping]:
    return query.apply(store.list())


class NotebookMappingFactor(Protocol):
    """One step of the notebook mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: NotebookMapping, value: float) -> float: ...


@dataclass
class CapNotebookMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: NotebookMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredNotebookMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: NotebookMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingNotebookMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: NotebookMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NotebookMappingEngine:
    """Runs the notebook mapping steps in order and keeps a trace of each."""

    steps: list[NotebookMappingFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: NotebookMapping) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[NotebookMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_notebook_mapping_engine() -> NotebookMappingEngine:
    return NotebookMappingEngine(
        steps=[CapNotebookMappingAdjuster(cap=5977.0), TieredNotebookMappingAdjuster(bounds=[719.0, 2470.0, 9167.0], rates=[0.93, 1.1, 0.97]), RoundingNotebookMappingAdjuster(step=5.0)],
        trace=[],
        floor=1.4,
        ceiling=45912.7,
    )


@dataclass
class NotebookMappingWorkflow:
    """Moves notebook mappings through their life cycle and keeps a journal of what it did."""

    store: NotebookMappingStore
    validator: NotebookMappingValidator
    clock: Clock
    journal: list[str]
    engine: NotebookMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(NotebookMappingStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(NotebookMappingStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook mapping {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_notebook_mapping_workflow(store: NotebookMappingStore, clock: Clock) -> NotebookMappingWorkflow:
    return NotebookMappingWorkflow(
        store=store,
        validator=default_notebook_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_notebook_mapping_engine(),
    )


def notebook_mapping_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def notebook_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 38648.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 38648.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_notebook_mapping_code(code: str) -> str:
    """Puts a notebook mapping code in its canonical NM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("NM-"):
        return clean
    return f"NM-{clean.replace(' ', '-')}"
