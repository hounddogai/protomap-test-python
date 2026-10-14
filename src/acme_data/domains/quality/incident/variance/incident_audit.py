"""Incident audits: the record, its validation rules, stores, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class IncidentAuditStatus(StrEnum):
    """Where a incident audit is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class IncidentAudit:
    """A incident audit. Its code is unique within a tenant."""

    code: str
    title: str
    updated_at: int
    quantity: int
    sample_rate: float
    floor_value: float
    amount: float
    pinned: bool
    region: str
    retries: int
    status: IncidentAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentAuditStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: IncidentAuditStatus) -> bool:
        match self.status:
            case IncidentAuditStatus.CREATED:
                match next_:
                    case IncidentAuditStatus.VALIDATED | IncidentAuditStatus.RETIRED:
                        return True
                return False
            case IncidentAuditStatus.VALIDATED:
                match next_:
                    case IncidentAuditStatus.RETIRED:
                        return True
                return False
            case IncidentAuditStatus.PUBLISHED:
                return next_ == IncidentAuditStatus.RETIRED
        return False

    def move_to(self, next_: IncidentAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'incident audit'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.updated_at) * float(self.quantity), 2)

    def copy(self) -> IncidentAudit:
        return IncidentAudit(
            code=self.code,
            title=self.title,
            updated_at=self.updated_at,
            quantity=self.quantity,
            sample_rate=self.sample_rate,
            floor_value=self.floor_value,
            amount=self.amount,
            pinned=self.pinned,
            region=self.region,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_incident_audit(code: str, title: str) -> IncidentAudit:
    """Starts a incident audit in status created."""
    return IncidentAudit(
        code=code,
        title=title,
        updated_at=0,
        quantity=0,
        sample_rate=0.0,
        floor_value=0.0,
        amount=0.0,
        pinned=False,
        region="",
        retries=0,
        status=IncidentAuditStatus.CREATED,
    )


class IncidentAuditRule(Protocol):
    """A rule a incident audit must pass. Check returns its problems, or none."""

    def check(self, item: IncidentAudit) -> list[str]: ...


@dataclass
class IncidentAuditTitleLengthRule:
    max_length: int

    def check(self, item: IncidentAudit) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentAuditRequiredTitleRule:
    message: str

    def check(self, item: IncidentAudit) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentAuditCodePrefixRule:
    prefix: str

    def check(self, item: IncidentAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class IncidentAuditQuantityRangeRule:
    min: int
    max: int

    def check(self, item: IncidentAudit) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IncidentAuditValidator:
    """Runs every rule of a incident audit."""

    rules: list[IncidentAuditRule]

    def validate(self, item: IncidentAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: IncidentAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IncidentAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_incident_audit_validator() -> IncidentAuditValidator:
    return IncidentAuditValidator(
        rules=[IncidentAuditTitleLengthRule(max_length=16), IncidentAuditRequiredTitleRule(message="incident audit needs an entry"), IncidentAuditCodePrefixRule(prefix="OPS"), IncidentAuditQuantityRangeRule(min=120, max=86400)],
    )


class IncidentAuditStore(Protocol):
    """Keeps incident audits by code."""

    def find(self, code: str) -> IncidentAudit | None: ...

    def save(self, item: IncidentAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IncidentAudit]: ...


@dataclass
class MemoryIncidentAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IncidentAudit]
    order: list[str]

    def find(self, code: str) -> IncidentAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IncidentAudit) -> None:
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

    def list(self) -> list[IncidentAudit]:
        out: list[IncidentAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_incident_audit_store() -> IncidentAuditStore:
    return MemoryIncidentAuditStore(items={}, order=[])


@dataclass
class CachedIncidentAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIncidentAuditStore
    entries: dict[str, IncidentAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IncidentAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IncidentAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IncidentAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IncidentAudit]:
        return self.inner.list()


def new_cached_incident_audit_store(inner: MemoryIncidentAuditStore, ttl: int, clock: Clock) -> IncidentAuditStore:
    return CachedIncidentAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IncidentAuditQuery:
    """Selects incident audits. Empty fields match all."""

    region: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: IncidentAudit) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IncidentAudit]) -> list[IncidentAudit]:
        matched: list[IncidentAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_incident_audits(store: IncidentAuditStore, query: IncidentAuditQuery) -> list[IncidentAudit]:
    return query.apply(store.list())


def incident_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 64842.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 64842.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_incident_audit(score: float) -> str:
    """Names the band a incident audit score falls in."""
    if score < 8.8:
        return "ok"
    if score < 69.9:
        return "critical"
    if score < 71.2:
        return "watch"
    if score < 83.3:
        return "elevated"
    return "high"


def incident_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.85
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
