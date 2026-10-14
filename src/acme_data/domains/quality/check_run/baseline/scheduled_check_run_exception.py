"""Scheduled check run exceptions: the record, its validation rules, stores, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.run_score.tiered_check_run_baseline import (
    TieredCheckRunBaseline,
    tiered_check_run_baseline_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class ScheduledCheckRunExceptionStatus(StrEnum):
    """Where a scheduled check run exception is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ScheduledCheckRunException:
    """One scheduled check run exception, with what the planners need to act on it."""

    code: str
    title: str
    created_at: int
    weight: float
    column: str
    timezone: str
    status: ScheduledCheckRunExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledCheckRunExceptionStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ScheduledCheckRunExceptionStatus) -> bool:
        match self.status:
            case ScheduledCheckRunExceptionStatus.IDLE:
                match next_:
                    case ScheduledCheckRunExceptionStatus.STOPPED:
                        return True
                return False
            case ScheduledCheckRunExceptionStatus.WARMING:
                return next_ == ScheduledCheckRunExceptionStatus.DRAINING or next_ == ScheduledCheckRunExceptionStatus.STOPPED
            case ScheduledCheckRunExceptionStatus.READY:
                return next_ == ScheduledCheckRunExceptionStatus.DRAINING
            case ScheduledCheckRunExceptionStatus.DRAINING:
                return next_ == ScheduledCheckRunExceptionStatus.STOPPED
        return False

    def move_to(self, next_: ScheduledCheckRunExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled check run exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'scheduled check run exception'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.created_at) + self.weight, 2)

    def copy(self) -> ScheduledCheckRunException:
        return ScheduledCheckRunException(
            code=self.code,
            title=self.title,
            created_at=self.created_at,
            weight=self.weight,
            column=self.column,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_check_run_exception(code: str, title: str) -> ScheduledCheckRunException:
    """Starts a scheduled check run exception in status idle."""
    return ScheduledCheckRunException(
        code=code,
        title=title,
        created_at=0,
        weight=0.0,
        column="",
        timezone="",
        status=ScheduledCheckRunExceptionStatus.IDLE,
    )


class ScheduledCheckRunExceptionRule(Protocol):
    """A rule a scheduled check run exception must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledCheckRunException) -> list[str]: ...


@dataclass
class ScheduledCheckRunExceptionRequiredTitleRule:
    message: str

    def check(self, item: ScheduledCheckRunException) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledCheckRunExceptionCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledCheckRunException) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledCheckRunExceptionTitleLengthRule:
    max_length: int

    def check(self, item: ScheduledCheckRunException) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledCheckRunExceptionWeightRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledCheckRunException) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class ScheduledCheckRunExceptionRequiredColumnRule:
    message: str

    def check(self, item: ScheduledCheckRunException) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledCheckRunExceptionValidator:
    """Runs every rule of a scheduled check run exception."""

    rules: list[ScheduledCheckRunExceptionRule]

    def validate(self, item: ScheduledCheckRunException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledCheckRunException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledCheckRunException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_check_run_exception_validator() -> ScheduledCheckRunExceptionValidator:
    return ScheduledCheckRunExceptionValidator(
        rules=[ScheduledCheckRunExceptionRequiredTitleRule(message="scheduled check run exception needs an entry"), ScheduledCheckRunExceptionCodePrefixRule(prefix="OPS"), ScheduledCheckRunExceptionTitleLengthRule(max_length=255), ScheduledCheckRunExceptionWeightRangeRule(min=1.0, max=3948.1), ScheduledCheckRunExceptionRequiredColumnRule(message="scheduled check run exception needs this field")],
    )


class ScheduledCheckRunExceptionStore(Protocol):
    """Keeps scheduled check run exceptions by code."""

    def find(self, code: str) -> ScheduledCheckRunException | None: ...

    def save(self, item: ScheduledCheckRunException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledCheckRunException]: ...


@dataclass
class MemoryScheduledCheckRunExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledCheckRunException]
    order: list[str]

    def find(self, code: str) -> ScheduledCheckRunException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledCheckRunException) -> None:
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

    def list(self) -> list[ScheduledCheckRunException]:
        out: list[ScheduledCheckRunException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_check_run_exception_store() -> ScheduledCheckRunExceptionStore:
    return MemoryScheduledCheckRunExceptionStore(items={}, order=[])


@dataclass
class CachedScheduledCheckRunExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledCheckRunExceptionStore
    entries: dict[str, ScheduledCheckRunException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledCheckRunException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledCheckRunException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledCheckRunException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledCheckRunException]:
        return self.inner.list()


def new_cached_scheduled_check_run_exception_store(
    inner: MemoryScheduledCheckRunExceptionStore,
    ttl: int,
    clock: Clock,
) -> ScheduledCheckRunExceptionStore:
    return CachedScheduledCheckRunExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledCheckRunExceptionQuery:
    """Selects scheduled check run exceptions. Empty fields match all."""

    title: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledCheckRunException) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledCheckRunException]) -> list[ScheduledCheckRunException]:
        matched: list[ScheduledCheckRunException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_check_run_exceptions(
    store: ScheduledCheckRunExceptionStore,
    query: ScheduledCheckRunExceptionQuery,
) -> list[ScheduledCheckRunException]:
    return query.apply(store.list())


@dataclass
class ScheduledCheckRunExceptionService:
    """Moves scheduled check run exceptions through their life cycle and keeps a journal of what it did."""

    store: ScheduledCheckRunExceptionStore
    validator: ScheduledCheckRunExceptionValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled check run exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledCheckRunExceptionStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled check run exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledCheckRunExceptionStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_scheduled_check_run_exception_service(
    store: ScheduledCheckRunExceptionStore,
    clock: Clock,
) -> ScheduledCheckRunExceptionService:
    return ScheduledCheckRunExceptionService(
        store=store,
        validator=default_scheduled_check_run_exception_validator(),
        clock=clock,
        journal=[],
    )


def normalize_scheduled_check_run_exception_code(code: str) -> str:
    """Puts a scheduled check run exception code in its canonical SCRE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCRE-"):
        return clean
    return f"SCRE-{clean.replace(' ', '-')}"


def classify_scheduled_check_run_exception(score: float) -> str:
    """Names the band a scheduled check run exception score falls in."""
    if score < 1.1:
        return "low"
    if score < 63.3:
        return "critical"
    if score < 73.8:
        return "high"
    return "elevated"


def summarize_tiered_check_run_baselines_for_exception(items: list[TieredCheckRunBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_scheduled_check_run_exceptions_from_baseline(
    items: list[TieredCheckRunBaseline],
) -> list[ScheduledCheckRunException]:
    out: list[ScheduledCheckRunException] = []
    for item in items:
        derived = new_scheduled_check_run_exception(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def normalize_scheduled_check_run_exception(item: ScheduledCheckRunException) -> str:
    return tiered_check_run_baseline_bucket(item.weighted_load())
