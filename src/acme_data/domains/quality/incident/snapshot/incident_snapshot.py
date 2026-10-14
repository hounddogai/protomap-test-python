"""Incident snapshots: the record, its validation rules, stores, workflow, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.summary.expectation_audit import (
    ExpectationAudit,
    expectation_audit_bucket,
)
from acme_data.domains.quality.incident.agreement.incident_agreement import IncidentAgreement
from acme_data.domains.quality.incident.agreement.scheduled_incident_baseline import (
    scheduled_incident_baseline_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class IncidentSnapshotStatus(StrEnum):
    """Where a incident snapshot is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class IncidentSnapshot:
    """One incident snapshot, with what the planners need to act on it."""

    code: str
    title: str
    schema_version: int
    amount: float
    score: float
    region: str
    margin: float
    drift: float
    contact_email: str
    phone: str
    ends_at: int
    status: IncidentSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentSnapshotStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: IncidentSnapshotStatus) -> bool:
        match self.status:
            case IncidentSnapshotStatus.REQUESTED:
                match next_:
                    case IncidentSnapshotStatus.REVOKED:
                        return True
                return False
            case IncidentSnapshotStatus.GRANTED:
                return next_ == IncidentSnapshotStatus.REVOKED
            case IncidentSnapshotStatus.REVOKED:
                return next_ == IncidentSnapshotStatus.EXPIRED
        return False

    def move_to(self, next_: IncidentSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_total(self) -> float:
        return round(self.score * self.amount, 2)

    def copy(self) -> IncidentSnapshot:
        return IncidentSnapshot(
            code=self.code,
            title=self.title,
            schema_version=self.schema_version,
            amount=self.amount,
            score=self.score,
            region=self.region,
            margin=self.margin,
            drift=self.drift,
            contact_email=self.contact_email,
            phone=self.phone,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_incident_snapshot(code: str, title: str) -> IncidentSnapshot:
    """Starts a incident snapshot in status requested."""
    return IncidentSnapshot(
        code=code,
        title=title,
        schema_version=0,
        amount=0.0,
        score=0.0,
        region="",
        margin=0.0,
        drift=0.0,
        contact_email="",
        phone="",
        ends_at=0,
        status=IncidentSnapshotStatus.REQUESTED,
    )


class IncidentSnapshotRule(Protocol):
    """A rule a incident snapshot must pass. Check returns its problems, or none."""

    def check(self, item: IncidentSnapshot) -> list[str]: ...


@dataclass
class IncidentSnapshotRequiredTitleRule:
    message: str

    def check(self, item: IncidentSnapshot) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentSnapshotAmountRangeRule:
    min: float
    max: float

    def check(self, item: IncidentSnapshot) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class IncidentSnapshotAllowedPhoneRule:
    allowed: list[str]

    def check(self, item: IncidentSnapshot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.phone) in self.allowed:
            return [f"phone {item.phone} is missing"]
        return []


@dataclass
class IncidentSnapshotRegionLengthRule:
    max_length: int

    def check(self, item: IncidentSnapshot) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentSnapshotValidator:
    """Runs every rule of a incident snapshot."""

    rules: list[IncidentSnapshotRule]

    def validate(self, item: IncidentSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IncidentSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IncidentSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_incident_snapshot_validator() -> IncidentSnapshotValidator:
    return IncidentSnapshotValidator(
        rules=[IncidentSnapshotRequiredTitleRule(message="incident snapshot needs this field"), IncidentSnapshotAmountRangeRule(min=6.5, max=2234.7), IncidentSnapshotAllowedPhoneRule(allowed=[]), IncidentSnapshotRegionLengthRule(max_length=1000)],
    )


class IncidentSnapshotStore(Protocol):
    """Keeps incident snapshots by code."""

    def find(self, code: str) -> IncidentSnapshot | None: ...

    def save(self, item: IncidentSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IncidentSnapshot]: ...


@dataclass
class MemoryIncidentSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IncidentSnapshot]
    order: list[str]

    def find(self, code: str) -> IncidentSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IncidentSnapshot) -> None:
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

    def list(self) -> list[IncidentSnapshot]:
        out: list[IncidentSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_incident_snapshot_store() -> IncidentSnapshotStore:
    return MemoryIncidentSnapshotStore(items={}, order=[])


@dataclass
class CachedIncidentSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIncidentSnapshotStore
    entries: dict[str, IncidentSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IncidentSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IncidentSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IncidentSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IncidentSnapshot]:
        return self.inner.list()


def new_cached_incident_snapshot_store(
    inner: MemoryIncidentSnapshotStore,
    ttl: int,
    clock: Clock,
) -> IncidentSnapshotStore:
    return CachedIncidentSnapshotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IncidentSnapshotQuery:
    """Selects incident snapshots. Empty fields match all."""

    region: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: IncidentSnapshot) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IncidentSnapshot]) -> list[IncidentSnapshot]:
        matched: list[IncidentSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_incident_snapshots(store: IncidentSnapshotStore, query: IncidentSnapshotQuery) -> list[IncidentSnapshot]:
    return query.apply(store.list())


@dataclass
class IncidentSnapshotWorkflow:
    """Moves incident snapshots through their life cycle and keeps a journal of what it did."""

    store: IncidentSnapshotStore
    validator: IncidentSnapshotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(IncidentSnapshotStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IncidentSnapshotStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_incident_snapshot_workflow(store: IncidentSnapshotStore, clock: Clock) -> IncidentSnapshotWorkflow:
    return IncidentSnapshotWorkflow(
        store=store,
        validator=default_incident_snapshot_validator(),
        clock=clock,
        journal=[],
    )


def incident_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 87433.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 87433.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_incident_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_incident_snapshot_code(code: str) -> str:
    """Puts a incident snapshot code in its canonical IS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("IS-"):
        return clean
    return f"IS-{clean.replace(' ', '-')}"


def summarize_expectation_audits_for_snapshot(items: list[ExpectationAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_incident_snapshots_from_audit(items: list[ExpectationAudit]) -> list[IncidentSnapshot]:
    out: list[IncidentSnapshot] = []
    for item in items:
        derived = new_incident_snapshot(item.code + "-plan", item.label())
        out.append(derived)
    return out


def assign_incident_snapshot(item: IncidentSnapshot) -> str:
    return expectation_audit_bucket(item.weighted_total())


def summarize_incident_agreements_for_snapshot(items: list[IncidentAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_incident_snapshots_from_agreement(items: list[IncidentAgreement]) -> list[IncidentSnapshot]:
    out: list[IncidentSnapshot] = []
    for item in items:
        derived = new_incident_snapshot(item.code + "-next", item.label())
        out.append(derived)
    return out


def normalize_incident_snapshot(item: IncidentSnapshot) -> str:
    return scheduled_incident_baseline_bucket(item.weighted_total())
