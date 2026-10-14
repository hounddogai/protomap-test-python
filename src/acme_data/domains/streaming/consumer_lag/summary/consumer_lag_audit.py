"""Consumer lag audits: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.template.consumer_lag_agreement import ConsumerLagAgreement
from acme_data.domains.streaming.consumer_lag.template.weighted_consumer_lag_template import (
    weighted_consumer_lag_template_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ConsumerLagAuditStatus(StrEnum):
    """Where a consumer lag audit is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ConsumerLagAudit:
    """A consumer lag audit. Its code is unique within a tenant."""

    code: str
    name: str
    region: str
    column: str
    model_id: str
    segment: str
    created_at: int
    capacity: int
    attempts: int
    status: ConsumerLagAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagAuditStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagAuditStatus) -> bool:
        match self.status:
            case ConsumerLagAuditStatus.PLANNED:
                return next_ == ConsumerLagAuditStatus.SCHEDULED
            case ConsumerLagAuditStatus.SCHEDULED:
                return next_ == ConsumerLagAuditStatus.COMPLETED or next_ == ConsumerLagAuditStatus.CANCELLED
            case ConsumerLagAuditStatus.IN_PROGRESS:
                return next_ == ConsumerLagAuditStatus.COMPLETED or next_ == ConsumerLagAuditStatus.CANCELLED
            case ConsumerLagAuditStatus.COMPLETED:
                return next_ == ConsumerLagAuditStatus.CANCELLED
        return False

    def move_to(self, next_: ConsumerLagAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_exposure(self) -> float:
        return round(float(self.capacity) + float(self.attempts), 2)

    def copy(self) -> ConsumerLagAudit:
        return ConsumerLagAudit(
            code=self.code,
            name=self.name,
            region=self.region,
            column=self.column,
            model_id=self.model_id,
            segment=self.segment,
            created_at=self.created_at,
            capacity=self.capacity,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_consumer_lag_audit(code: str, name: str) -> ConsumerLagAudit:
    """Starts a consumer lag audit in status planned."""
    return ConsumerLagAudit(
        code=code,
        name=name,
        region="",
        column="",
        model_id="",
        segment="",
        created_at=0,
        capacity=0,
        attempts=0,
        status=ConsumerLagAuditStatus.PLANNED,
    )


class ConsumerLagAuditRule(Protocol):
    """A rule a consumer lag audit must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagAudit) -> list[str]: ...


@dataclass
class ConsumerLagAuditColumnLengthRule:
    max_length: int

    def check(self, item: ConsumerLagAudit) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagAuditAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: ConsumerLagAudit) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class ConsumerLagAuditRequiredCodeRule:
    message: str

    def check(self, item: ConsumerLagAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagAuditValidator:
    """Runs every rule of a consumer lag audit."""

    rules: list[ConsumerLagAuditRule]

    def validate(self, item: ConsumerLagAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsumerLagAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_audit_validator() -> ConsumerLagAuditValidator:
    return ConsumerLagAuditValidator(
        rules=[ConsumerLagAuditColumnLengthRule(max_length=16), ConsumerLagAuditAttemptsRangeRule(min=255, max=1000), ConsumerLagAuditRequiredCodeRule(message="consumer lag audit needs a value")],
    )


class ConsumerLagAuditStore(Protocol):
    """Keeps consumer lag audits by code."""

    def find(self, code: str) -> ConsumerLagAudit | None: ...

    def save(self, item: ConsumerLagAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsumerLagAudit]: ...


@dataclass
class MemoryConsumerLagAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsumerLagAudit]
    order: list[str]

    def find(self, code: str) -> ConsumerLagAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsumerLagAudit) -> None:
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

    def list(self) -> list[ConsumerLagAudit]:
        out: list[ConsumerLagAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consumer_lag_audit_store() -> ConsumerLagAuditStore:
    return MemoryConsumerLagAuditStore(items={}, order=[])


@dataclass
class CachedConsumerLagAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsumerLagAuditStore
    entries: dict[str, ConsumerLagAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsumerLagAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsumerLagAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsumerLagAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsumerLagAudit]:
        return self.inner.list()


def new_cached_consumer_lag_audit_store(
    inner: MemoryConsumerLagAuditStore,
    ttl: int,
    clock: Clock,
) -> ConsumerLagAuditStore:
    return CachedConsumerLagAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsumerLagAuditQuery:
    """Selects consumer lag audits. Empty fields match all."""

    region: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsumerLagAudit) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsumerLagAudit]) -> list[ConsumerLagAudit]:
        matched: list[ConsumerLagAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consumer_lag_audits(store: ConsumerLagAuditStore, query: ConsumerLagAuditQuery) -> list[ConsumerLagAudit]:
    return query.apply(store.list())


@dataclass
class ConsumerLagAuditView:
    """How screens and exports show a consumer lag audit."""

    code: str
    name_text: str
    region_text: str
    column_text: str
    model_id: str
    segment: str
    created_at_text: str
    capacity: str
    attempts: str
    status_label: str


def to_consumer_lag_audit_view(item: ConsumerLagAudit) -> ConsumerLagAuditView:
    return ConsumerLagAuditView(
        code=item.code,
        name_text=item.name,
        region_text=truncate(item.region, 120),
        column_text=item.column,
        model_id=item.model_id,
        segment=item.segment,
        created_at_text=str(item.created_at),
        capacity=str(item.capacity),
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_consumer_lag_audit_views(items: list[ConsumerLagAudit]) -> list[ConsumerLagAuditView]:
    views: list[ConsumerLagAuditView] = []
    for item in items:
        views.append(to_consumer_lag_audit_view(item))
    return views


def sum_consumer_lag_audit_view(view: ConsumerLagAuditView) -> float:
    parsed_created_at = int(view.created_at_text)
    parsed_capacity = int(view.capacity)
    parsed_attempts = int(view.attempts)
    return float(parsed_created_at) + float(parsed_capacity) + float(parsed_attempts)


@dataclass
class ConsumerLagAuditDesk:
    """Moves consumer lag audits through their life cycle and keeps a journal of what it did."""

    store: ConsumerLagAuditStore
    validator: ConsumerLagAuditValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsumerLagAuditStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsumerLagAuditStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_consumer_lag_audit_desk(store: ConsumerLagAuditStore, clock: Clock) -> ConsumerLagAuditDesk:
    return ConsumerLagAuditDesk(
        store=store,
        validator=default_consumer_lag_audit_validator(),
        clock=clock,
        journal=[],
    )


def normalize_consumer_lag_audit_code(code: str) -> str:
    """Puts a consumer lag audit code in its canonical CLA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CLA-"):
        return clean
    return f"CLA-{clean.replace(' ', '-')}"


def consumer_lag_audit_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_consumer_lag_agreements_for_audit(items: list[ConsumerLagAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_consumer_lag_audits_from_agreement(items: list[ConsumerLagAgreement]) -> list[ConsumerLagAudit]:
    out: list[ConsumerLagAudit] = []
    for item in items:
        derived = new_consumer_lag_audit(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def project_consumer_lag_audit(item: ConsumerLagAudit) -> str:
    return weighted_consumer_lag_template_bucket(item.adjusted_exposure())
