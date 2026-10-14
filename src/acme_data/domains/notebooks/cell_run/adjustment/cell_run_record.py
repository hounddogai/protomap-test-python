"""Cell run records: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.parameter_score.parameter_profile import (
    ParameterProfile,
    parameter_profile_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CellRunRecordStatus(StrEnum):
    """Where a cell run record is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CellRunRecord:
    """The record of a cell run record and its current status."""

    code: str
    name: str
    minimum: float
    starts_at: int
    score: float
    batch_size: int
    window_days: int
    region: str
    created_at: int
    budget: float
    status: CellRunRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunRecordStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CellRunRecordStatus) -> bool:
        match self.status:
            case CellRunRecordStatus.REQUESTED:
                return next_ == CellRunRecordStatus.EXPIRED
            case CellRunRecordStatus.GRANTED:
                match next_:
                    case CellRunRecordStatus.REVOKED:
                        return True
                return False
            case CellRunRecordStatus.REVOKED:
                return next_ == CellRunRecordStatus.EXPIRED
        return False

    def move_to(self, next_: CellRunRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'cell run record'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.window_days) - self.minimum, 2)

    def copy(self) -> CellRunRecord:
        return CellRunRecord(
            code=self.code,
            name=self.name,
            minimum=self.minimum,
            starts_at=self.starts_at,
            score=self.score,
            batch_size=self.batch_size,
            window_days=self.window_days,
            region=self.region,
            created_at=self.created_at,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_cell_run_record(code: str, name: str) -> CellRunRecord:
    """Starts a cell run record in status requested."""
    return CellRunRecord(
        code=code,
        name=name,
        minimum=0.0,
        starts_at=0,
        score=0.0,
        batch_size=0,
        window_days=0,
        region="",
        created_at=0,
        budget=0.0,
        status=CellRunRecordStatus.REQUESTED,
    )


class CellRunRecordRule(Protocol):
    """A rule a cell run record must pass. Check returns its problems, or none."""

    def check(self, item: CellRunRecord) -> list[str]: ...


@dataclass
class CellRunRecordCodePrefixRule:
    prefix: str

    def check(self, item: CellRunRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CellRunRecordRequiredCodeRule:
    message: str

    def check(self, item: CellRunRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunRecordNameLengthRule:
    max_length: int

    def check(self, item: CellRunRecord) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunRecordBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: CellRunRecord) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class CellRunRecordStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: CellRunRecord) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CellRunRecordRequiredNameRule:
    message: str

    def check(self, item: CellRunRecord) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunRecordValidator:
    """Runs every rule of a cell run record."""

    rules: list[CellRunRecordRule]

    def validate(self, item: CellRunRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CellRunRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CellRunRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cell_run_record_validator() -> CellRunRecordValidator:
    return CellRunRecordValidator(
        rules=[CellRunRecordCodePrefixRule(prefix="Q"), CellRunRecordRequiredCodeRule(message="cell run record needs this field"), CellRunRecordNameLengthRule(max_length=120), CellRunRecordBatchSizeRangeRule(min=16, max=64), CellRunRecordStartsAtRangeRule(min=1000, max=3600), CellRunRecordRequiredNameRule(message="cell run record needs this field")],
    )


class CellRunRecordStore(Protocol):
    """Keeps cell run records by code."""

    def find(self, code: str) -> CellRunRecord | None: ...

    def save(self, item: CellRunRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CellRunRecord]: ...


@dataclass
class MemoryCellRunRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CellRunRecord]
    order: list[str]

    def find(self, code: str) -> CellRunRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CellRunRecord) -> None:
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

    def list(self) -> list[CellRunRecord]:
        out: list[CellRunRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cell_run_record_store() -> CellRunRecordStore:
    return MemoryCellRunRecordStore(items={}, order=[])


@dataclass
class CachedCellRunRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCellRunRecordStore
    entries: dict[str, CellRunRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CellRunRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CellRunRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CellRunRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CellRunRecord]:
        return self.inner.list()


def new_cached_cell_run_record_store(inner: MemoryCellRunRecordStore, ttl: int, clock: Clock) -> CellRunRecordStore:
    return CachedCellRunRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CellRunRecordQuery:
    """Selects cell run records. Empty fields match all."""

    region: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: CellRunRecord) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CellRunRecord]) -> list[CellRunRecord]:
        matched: list[CellRunRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cell_run_records(store: CellRunRecordStore, query: CellRunRecordQuery) -> list[CellRunRecord]:
    return query.apply(store.list())


@dataclass
class CellRunRecordView:
    """How screens and exports show a cell run record."""

    code: str
    name: str
    minimum: str
    starts_at: str
    score: str
    batch_size: str
    window_days: str
    region: str
    created_at: str
    budget: str
    status_label: str


def to_cell_run_record_view(item: CellRunRecord) -> CellRunRecordView:
    return CellRunRecordView(
        code=item.code,
        name=truncate(item.name, 64),
        minimum=format(item.minimum, ".2f"),
        starts_at=str(item.starts_at),
        score=format(item.score, ".2f"),
        batch_size=str(item.batch_size),
        window_days=str(item.window_days),
        region=truncate(item.region, 40),
        created_at=str(item.created_at),
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_cell_run_record_views(items: list[CellRunRecord]) -> list[CellRunRecordView]:
    views: list[CellRunRecordView] = []
    for item in items:
        views.append(to_cell_run_record_view(item))
    return views


def sum_cell_run_record_view(view: CellRunRecordView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_starts_at = int(view.starts_at)
    parsed_score = float(view.score)
    return parsed_minimum + float(parsed_starts_at) + parsed_score


@dataclass
class CellRunRecordManager:
    """Moves cell run records through their life cycle and keeps a journal of what it did."""

    store: CellRunRecordStore
    validator: CellRunRecordValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run record {code} not found")
        self.validator.require_valid(item)
        item.move_to(CellRunRecordStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CellRunRecordStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_cell_run_record_manager(store: CellRunRecordStore, clock: Clock) -> CellRunRecordManager:
    return CellRunRecordManager(store=store, validator=default_cell_run_record_validator(), clock=clock, journal=[])


def classify_cell_run_record(score: float) -> str:
    """Names the band a cell run record score falls in."""
    if score < 9.7:
        return "critical"
    if score < 22.6:
        return "minimal"
    if score < 76.0:
        return "watch"
    if score < 76.5:
        return "low"
    return "medium"


def probe_cell_run_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cell-run-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def cell_run_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def cell_run_record_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_parameter_profiles_for_record(items: list[ParameterProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_cell_run_records_from_profile(items: list[ParameterProfile]) -> list[CellRunRecord]:
    out: list[CellRunRecord] = []
    for item in items:
        derived = new_cell_run_record(item.code + "-next", item.label())
        out.append(derived)
    return out


def summarize_cell_run_record(item: CellRunRecord) -> float:
    return parameter_profile_weight(7, True)
