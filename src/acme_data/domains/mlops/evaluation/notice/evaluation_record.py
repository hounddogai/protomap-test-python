"""Evaluation records: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class EvaluationRecordStatus(StrEnum):
    """Where a evaluation record is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class EvaluationRecord:
    """A evaluation record. Its code is unique within a tenant."""

    code: str
    name: str
    cost: float
    schema_version: int
    window_days: int
    ends_at: int
    attributes: dict[str, str]
    feature_name: str
    grace_days: int
    score: float
    status: EvaluationRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationRecordStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: EvaluationRecordStatus) -> bool:
        match self.status:
            case EvaluationRecordStatus.PLANNED:
                return next_ == EvaluationRecordStatus.SCHEDULED or next_ == EvaluationRecordStatus.CANCELLED
            case EvaluationRecordStatus.SCHEDULED:
                match next_:
                    case EvaluationRecordStatus.COMPLETED:
                        return True
                return False
            case EvaluationRecordStatus.IN_PROGRESS:
                match next_:
                    case EvaluationRecordStatus.COMPLETED:
                        return True
                return False
            case EvaluationRecordStatus.COMPLETED:
                return next_ == EvaluationRecordStatus.CANCELLED
        return False

    def move_to(self, next_: EvaluationRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{'evaluation record'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_total(self) -> float:
        return round(self.score - float(self.ends_at), 2)

    def copy(self) -> EvaluationRecord:
        return EvaluationRecord(
            code=self.code,
            name=self.name,
            cost=self.cost,
            schema_version=self.schema_version,
            window_days=self.window_days,
            ends_at=self.ends_at,
            attributes=self.attributes,
            feature_name=self.feature_name,
            grace_days=self.grace_days,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_evaluation_record(code: str, name: str) -> EvaluationRecord:
    """Starts a evaluation record in status planned."""
    return EvaluationRecord(
        code=code,
        name=name,
        cost=0.0,
        schema_version=0,
        window_days=0,
        ends_at=0,
        attributes={},
        feature_name="",
        grace_days=0,
        score=0.0,
        status=EvaluationRecordStatus.PLANNED,
    )


class EvaluationRecordRule(Protocol):
    """A rule a evaluation record must pass. Check returns its problems, or none."""

    def check(self, item: EvaluationRecord) -> list[str]: ...


@dataclass
class EvaluationRecordWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: EvaluationRecord) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class EvaluationRecordSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: EvaluationRecord) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class EvaluationRecordFeatureNameLengthRule:
    max_length: int

    def check(self, item: EvaluationRecord) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationRecordValidator:
    """Runs every rule of a evaluation record."""

    rules: list[EvaluationRecordRule]

    def validate(self, item: EvaluationRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: EvaluationRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[EvaluationRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_evaluation_record_validator() -> EvaluationRecordValidator:
    return EvaluationRecordValidator(
        rules=[EvaluationRecordWindowDaysRangeRule(min=32, max=64), EvaluationRecordSchemaVersionRangeRule(min=32, max=64), EvaluationRecordFeatureNameLengthRule(max_length=64)],
    )


class EvaluationRecordStore(Protocol):
    """Keeps evaluation records by code."""

    def find(self, code: str) -> EvaluationRecord | None: ...

    def save(self, item: EvaluationRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[EvaluationRecord]: ...


@dataclass
class MemoryEvaluationRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, EvaluationRecord]
    order: list[str]

    def find(self, code: str) -> EvaluationRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: EvaluationRecord) -> None:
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

    def list(self) -> list[EvaluationRecord]:
        out: list[EvaluationRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_evaluation_record_store() -> EvaluationRecordStore:
    return MemoryEvaluationRecordStore(items={}, order=[])


@dataclass
class CachedEvaluationRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryEvaluationRecordStore
    entries: dict[str, EvaluationRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> EvaluationRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> EvaluationRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: EvaluationRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[EvaluationRecord]:
        return self.inner.list()


def new_cached_evaluation_record_store(
    inner: MemoryEvaluationRecordStore,
    ttl: int,
    clock: Clock,
) -> EvaluationRecordStore:
    return CachedEvaluationRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class EvaluationRecordQuery:
    """Selects evaluation records. Empty fields match all."""

    name: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: EvaluationRecord) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[EvaluationRecord]) -> list[EvaluationRecord]:
        matched: list[EvaluationRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_evaluation_records(store: EvaluationRecordStore, query: EvaluationRecordQuery) -> list[EvaluationRecord]:
    return query.apply(store.list())


@dataclass
class EvaluationRecordView:
    """How screens and exports show a evaluation record."""

    code: str
    name: str
    cost: str
    schema_version_text: str
    window_days_text: str
    ends_at_text: str
    feature_name_text: str
    grace_days: str
    score: str
    status_label: str


def to_evaluation_record_view(item: EvaluationRecord) -> EvaluationRecordView:
    return EvaluationRecordView(
        code=item.code,
        name=truncate(item.name, 40),
        cost=format(item.cost, ".2f"),
        schema_version_text=str(item.schema_version),
        window_days_text=str(item.window_days),
        ends_at_text=str(item.ends_at),
        feature_name_text=truncate(item.feature_name, 120),
        grace_days=str(item.grace_days),
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_evaluation_record_views(items: list[EvaluationRecord]) -> list[EvaluationRecordView]:
    views: list[EvaluationRecordView] = []
    for item in items:
        views.append(to_evaluation_record_view(item))
    return views


def sum_evaluation_record_view(view: EvaluationRecordView) -> float:
    parsed_cost = float(view.cost)
    parsed_schema_version = int(view.schema_version_text)
    parsed_window_days = int(view.window_days_text)
    return parsed_cost + float(parsed_schema_version) + float(parsed_window_days)


@dataclass
class EvaluationRecordCoordinator:
    """Moves evaluation records through their life cycle and keeps a journal of what it did."""

    store: EvaluationRecordStore
    validator: EvaluationRecordValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation record {code} not found")
        self.validator.require_valid(item)
        item.move_to(EvaluationRecordStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(EvaluationRecordStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_evaluation_record_coordinator(store: EvaluationRecordStore, clock: Clock) -> EvaluationRecordCoordinator:
    return EvaluationRecordCoordinator(
        store=store,
        validator=default_evaluation_record_validator(),
        clock=clock,
        journal=[],
    )


def probe_evaluation_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("evaluation-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_evaluation_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
