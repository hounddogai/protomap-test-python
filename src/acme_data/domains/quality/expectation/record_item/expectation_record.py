"""Expectation records: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ExpectationRecordStatus(StrEnum):
    """Where a expectation record is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ExpectationRecord:
    """A expectation record as the expectation team keeps it."""

    code: str
    label: str
    score: float
    reviewer: str
    threshold: float
    approved: bool
    owner_id: str
    status: ExpectationRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationRecordStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ExpectationRecordStatus) -> bool:
        match self.status:
            case ExpectationRecordStatus.NEW:
                match next_:
                    case ExpectationRecordStatus.DONE:
                        return True
                return False
            case ExpectationRecordStatus.QUEUED:
                match next_:
                    case ExpectationRecordStatus.DONE | ExpectationRecordStatus.FAILED:
                        return True
                return False
            case ExpectationRecordStatus.RUNNING:
                match next_:
                    case ExpectationRecordStatus.DONE:
                        return True
                return False
            case ExpectationRecordStatus.DONE:
                match next_:
                    case ExpectationRecordStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ExpectationRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_exposure(self) -> float:
        return round(self.threshold * self.score, 2)

    def copy(self) -> ExpectationRecord:
        return ExpectationRecord(
            code=self.code,
            label=self.label,
            score=self.score,
            reviewer=self.reviewer,
            threshold=self.threshold,
            approved=self.approved,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_expectation_record(code: str, label: str) -> ExpectationRecord:
    """Starts a expectation record in status new."""
    return ExpectationRecord(
        code=code,
        label=label,
        score=0.0,
        reviewer="",
        threshold=0.0,
        approved=False,
        owner_id="",
        status=ExpectationRecordStatus.NEW,
    )


class ExpectationRecordRule(Protocol):
    """A rule a expectation record must pass. Check returns its problems, or none."""

    def check(self, item: ExpectationRecord) -> list[str]: ...


@dataclass
class ExpectationRecordApprovedGuardRule:
    limit: float

    def check(self, item: ExpectationRecord) -> list[str]:
        if item.approved and item.score > self.limit:
            return [f"score {item.score} exceeds {self.limit} while approved"]
        return []


@dataclass
class ExpectationRecordRequiredLabelRule:
    message: str

    def check(self, item: ExpectationRecord) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationRecordLabelLengthRule:
    max_length: int

    def check(self, item: ExpectationRecord) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationRecordOwnerIdLengthRule:
    max_length: int

    def check(self, item: ExpectationRecord) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationRecordValidator:
    """Runs every rule of a expectation record."""

    rules: list[ExpectationRecordRule]

    def validate(self, item: ExpectationRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExpectationRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExpectationRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_expectation_record_validator() -> ExpectationRecordValidator:
    return ExpectationRecordValidator(
        rules=[ExpectationRecordApprovedGuardRule(limit=7.1), ExpectationRecordRequiredLabelRule(message="expectation record needs a value"), ExpectationRecordLabelLengthRule(max_length=80), ExpectationRecordOwnerIdLengthRule(max_length=80)],
    )


class ExpectationRecordStore(Protocol):
    """Keeps expectation records by code."""

    def find(self, code: str) -> ExpectationRecord | None: ...

    def save(self, item: ExpectationRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExpectationRecord]: ...


@dataclass
class MemoryExpectationRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExpectationRecord]
    order: list[str]

    def find(self, code: str) -> ExpectationRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExpectationRecord) -> None:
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

    def list(self) -> list[ExpectationRecord]:
        out: list[ExpectationRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_expectation_record_store() -> ExpectationRecordStore:
    return MemoryExpectationRecordStore(items={}, order=[])


@dataclass
class CachedExpectationRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExpectationRecordStore
    entries: dict[str, ExpectationRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExpectationRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExpectationRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExpectationRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExpectationRecord]:
        return self.inner.list()


def new_cached_expectation_record_store(
    inner: MemoryExpectationRecordStore,
    ttl: int,
    clock: Clock,
) -> ExpectationRecordStore:
    return CachedExpectationRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExpectationRecordQuery:
    """Selects expectation records. Empty fields match all."""

    label: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExpectationRecord) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExpectationRecord]) -> list[ExpectationRecord]:
        matched: list[ExpectationRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_expectation_records(
    store: ExpectationRecordStore,
    query: ExpectationRecordQuery,
) -> list[ExpectationRecord]:
    return query.apply(store.list())


@dataclass
class ExpectationRecordCoordinator:
    """Moves expectation records through their life cycle and keeps a journal of what it did."""

    store: ExpectationRecordStore
    validator: ExpectationRecordValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"expectation record {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExpectationRecordStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"expectation record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExpectationRecordStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_expectation_record_coordinator(store: ExpectationRecordStore, clock: Clock) -> ExpectationRecordCoordinator:
    return ExpectationRecordCoordinator(
        store=store,
        validator=default_expectation_record_validator(),
        clock=clock,
        journal=[],
    )


def probe_expectation_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("expectation-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def expectation_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 24425.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 24425.0:
            break
        spent += amount
        accepted += 1
    return accepted
