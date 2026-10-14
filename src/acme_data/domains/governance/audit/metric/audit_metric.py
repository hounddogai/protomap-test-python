"""Audit metrics: the record, its validation rules, stores, workflow, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.audit_profile.batched_audit_digest import (
    normalize_batched_audit_digest_code,
)
from acme_data.domains.governance.audit.audit_profile.regional_audit_preference import RegionalAuditPreference
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class AuditMetricStatus(StrEnum):
    """Where a audit metric is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AuditMetric:
    """A audit metric as the audit team keeps it."""

    code: str
    label: str
    created_at: int
    phone: str
    bytes_scanned: int
    drift: float
    batch_size: int
    threshold: float
    status: AuditMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditMetricStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AuditMetricStatus) -> bool:
        match self.status:
            case AuditMetricStatus.REQUESTED:
                return next_ == AuditMetricStatus.EXPIRED
            case AuditMetricStatus.GRANTED:
                match next_:
                    case AuditMetricStatus.REVOKED | AuditMetricStatus.EXPIRED:
                        return True
                return False
            case AuditMetricStatus.REVOKED:
                return next_ == AuditMetricStatus.EXPIRED
        return False

    def move_to(self, next_: AuditMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'audit metric'} {self.code}"

    def weighted_volume(self) -> float:
        return round(self.threshold * self.drift, 2)

    def copy(self) -> AuditMetric:
        return AuditMetric(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            phone=self.phone,
            bytes_scanned=self.bytes_scanned,
            drift=self.drift,
            batch_size=self.batch_size,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_audit_metric(code: str, label: str) -> AuditMetric:
    """Starts a audit metric in status requested."""
    return AuditMetric(
        code=code,
        label=label,
        created_at=0,
        phone="",
        bytes_scanned=0,
        drift=0.0,
        batch_size=0,
        threshold=0.0,
        status=AuditMetricStatus.REQUESTED,
    )


class AuditMetricRule(Protocol):
    """A rule a audit metric must pass. Check returns its problems, or none."""

    def check(self, item: AuditMetric) -> list[str]: ...


@dataclass
class AuditMetricDriftRangeRule:
    min: float
    max: float

    def check(self, item: AuditMetric) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class AuditMetricPhoneLengthRule:
    max_length: int

    def check(self, item: AuditMetric) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditMetricBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: AuditMetric) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AuditMetricValidator:
    """Runs every rule of a audit metric."""

    rules: list[AuditMetricRule]

    def validate(self, item: AuditMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AuditMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_metric_validator() -> AuditMetricValidator:
    return AuditMetricValidator(
        rules=[AuditMetricDriftRangeRule(min=3.5, max=1765.9), AuditMetricPhoneLengthRule(max_length=120), AuditMetricBatchSizeRangeRule(min=120, max=255)],
    )


class AuditMetricStore(Protocol):
    """Keeps audit metrics by code."""

    def find(self, code: str) -> AuditMetric | None: ...

    def save(self, item: AuditMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AuditMetric]: ...


@dataclass
class MemoryAuditMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AuditMetric]
    order: list[str]

    def find(self, code: str) -> AuditMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AuditMetric) -> None:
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

    def list(self) -> list[AuditMetric]:
        out: list[AuditMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_audit_metric_store() -> AuditMetricStore:
    return MemoryAuditMetricStore(items={}, order=[])


@dataclass
class CachedAuditMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAuditMetricStore
    entries: dict[str, AuditMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AuditMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AuditMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AuditMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AuditMetric]:
        return self.inner.list()


def new_cached_audit_metric_store(inner: MemoryAuditMetricStore, ttl: int, clock: Clock) -> AuditMetricStore:
    return CachedAuditMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AuditMetricQuery:
    """Selects audit metrics. Empty fields match all."""

    label: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: AuditMetric) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AuditMetric]) -> list[AuditMetric]:
        matched: list[AuditMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_audit_metrics(store: AuditMetricStore, query: AuditMetricQuery) -> list[AuditMetric]:
    return query.apply(store.list())


@dataclass
class AuditMetricCoordinator:
    """Moves audit metrics through their life cycle and keeps a journal of what it did."""

    store: AuditMetricStore
    validator: AuditMetricValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(AuditMetricStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AuditMetricStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_audit_metric_coordinator(store: AuditMetricStore, clock: Clock) -> AuditMetricCoordinator:
    return AuditMetricCoordinator(store=store, validator=default_audit_metric_validator(), clock=clock, journal=[])


def audit_metric_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_audit_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def audit_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 21504.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 21504.0:
            break
        spent += amount
        accepted += 1
    return accepted


def audit_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.85
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_regional_audit_preferences_for_metric(items: list[RegionalAuditPreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_audit_metrics_from_preference(items: list[RegionalAuditPreference]) -> list[AuditMetric]:
    out: list[AuditMetric] = []
    for item in items:
        derived = new_audit_metric(item.code + "-next", item.label())
        out.append(derived)
    return out


def score_audit_metric(item: AuditMetric) -> str:
    return normalize_batched_audit_digest_code(item.code)
