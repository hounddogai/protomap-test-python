"""Adaptive access request notices: the record, its validation rules, stores, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.purpose_audit.adaptive_purpose_assignment import (
    AdaptivePurposeAssignment,
    adaptive_purpose_assignment_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class AdaptiveAccessRequestNoticeStatus(StrEnum):
    """Where a adaptive access request notice is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class AdaptiveAccessRequestNotice:
    """A adaptive access request notice as the access request team keeps it."""

    code: str
    label: str
    approved: bool
    bytes_scanned: int
    ceiling: float
    status: AdaptiveAccessRequestNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveAccessRequestNoticeStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveAccessRequestNoticeStatus) -> bool:
        match self.status:
            case AdaptiveAccessRequestNoticeStatus.NEW:
                match next_:
                    case AdaptiveAccessRequestNoticeStatus.RUNNING:
                        return True
                return False
            case AdaptiveAccessRequestNoticeStatus.QUEUED:
                return next_ == AdaptiveAccessRequestNoticeStatus.RUNNING or next_ == AdaptiveAccessRequestNoticeStatus.FAILED
            case AdaptiveAccessRequestNoticeStatus.RUNNING:
                match next_:
                    case AdaptiveAccessRequestNoticeStatus.DONE:
                        return True
                return False
            case AdaptiveAccessRequestNoticeStatus.DONE:
                match next_:
                    case AdaptiveAccessRequestNoticeStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveAccessRequestNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive access request notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_value(self) -> float:
        return round(self.ceiling - float(self.bytes_scanned), 2)

    def copy(self) -> AdaptiveAccessRequestNotice:
        return AdaptiveAccessRequestNotice(
            code=self.code,
            label=self.label,
            approved=self.approved,
            bytes_scanned=self.bytes_scanned,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_access_request_notice(code: str, label: str) -> AdaptiveAccessRequestNotice:
    """Starts a adaptive access request notice in status new."""
    return AdaptiveAccessRequestNotice(
        code=code,
        label=label,
        approved=False,
        bytes_scanned=0,
        ceiling=0.0,
        status=AdaptiveAccessRequestNoticeStatus.NEW,
    )


class AdaptiveAccessRequestNoticeRule(Protocol):
    """A rule a adaptive access request notice must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveAccessRequestNotice) -> list[str]: ...


@dataclass
class AdaptiveAccessRequestNoticeRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveAccessRequestNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveAccessRequestNoticeAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AdaptiveAccessRequestNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class AdaptiveAccessRequestNoticeApprovedGuardRule:
    limit: int

    def check(self, item: AdaptiveAccessRequestNotice) -> list[str]:
        if item.approved and item.bytes_scanned > self.limit:
            return [f"bytes scanned {item.bytes_scanned} exceeds {self.limit} while approved"]
        return []


@dataclass
class AdaptiveAccessRequestNoticeValidator:
    """Runs every rule of a adaptive access request notice."""

    rules: list[AdaptiveAccessRequestNoticeRule]

    def validate(self, item: AdaptiveAccessRequestNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveAccessRequestNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveAccessRequestNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_access_request_notice_validator() -> AdaptiveAccessRequestNoticeValidator:
    return AdaptiveAccessRequestNoticeValidator(
        rules=[AdaptiveAccessRequestNoticeRequiredCodeRule(message="adaptive access request notice needs this field"), AdaptiveAccessRequestNoticeAllowedCodeRule(allowed=["adaptive", "rolling"]), AdaptiveAccessRequestNoticeApprovedGuardRule(limit=86400)],
    )


class AdaptiveAccessRequestNoticeStore(Protocol):
    """Keeps adaptive access request notices by code."""

    def find(self, code: str) -> AdaptiveAccessRequestNotice | None: ...

    def save(self, item: AdaptiveAccessRequestNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveAccessRequestNotice]: ...


@dataclass
class MemoryAdaptiveAccessRequestNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveAccessRequestNotice]
    order: list[str]

    def find(self, code: str) -> AdaptiveAccessRequestNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveAccessRequestNotice) -> None:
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

    def list(self) -> list[AdaptiveAccessRequestNotice]:
        out: list[AdaptiveAccessRequestNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_access_request_notice_store() -> AdaptiveAccessRequestNoticeStore:
    return MemoryAdaptiveAccessRequestNoticeStore(items={}, order=[])


@dataclass
class CachedAdaptiveAccessRequestNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveAccessRequestNoticeStore
    entries: dict[str, AdaptiveAccessRequestNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveAccessRequestNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveAccessRequestNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveAccessRequestNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveAccessRequestNotice]:
        return self.inner.list()


def new_cached_adaptive_access_request_notice_store(
    inner: MemoryAdaptiveAccessRequestNoticeStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveAccessRequestNoticeStore:
    return CachedAdaptiveAccessRequestNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveAccessRequestNoticeQuery:
    """Selects adaptive access request notices. Empty fields match all."""

    label: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveAccessRequestNotice) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveAccessRequestNotice]) -> list[AdaptiveAccessRequestNotice]:
        matched: list[AdaptiveAccessRequestNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_access_request_notices(
    store: AdaptiveAccessRequestNoticeStore,
    query: AdaptiveAccessRequestNoticeQuery,
) -> list[AdaptiveAccessRequestNotice]:
    return query.apply(store.list())


@dataclass
class AdaptiveAccessRequestNoticeCoordinator:
    """Moves adaptive access request notices through their life cycle and keeps a journal of what it did."""

    store: AdaptiveAccessRequestNoticeStore
    validator: AdaptiveAccessRequestNoticeValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive access request notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveAccessRequestNoticeStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive access request notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveAccessRequestNoticeStatus.FAILED)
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


def new_adaptive_access_request_notice_coordinator(
    store: AdaptiveAccessRequestNoticeStore,
    clock: Clock,
) -> AdaptiveAccessRequestNoticeCoordinator:
    return AdaptiveAccessRequestNoticeCoordinator(
        store=store,
        validator=default_adaptive_access_request_notice_validator(),
        clock=clock,
        journal=[],
    )


def classify_adaptive_access_request_notice(score: float) -> str:
    """Names the band a adaptive access request notice score falls in."""
    if score < 37.6:
        return "high"
    if score < 39.3:
        return "low"
    if score < 59.7:
        return "ok"
    if score < 75.9:
        return "minimal"
    return "critical"


def adaptive_access_request_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 14292.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 14292.0:
            break
        spent += amount
        accepted += 1
    return accepted


def adaptive_access_request_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.24
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_adaptive_purpose_assignments_for_notice(items: list[AdaptivePurposeAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_adaptive_access_request_notices_from_assignment(
    items: list[AdaptivePurposeAssignment],
) -> list[AdaptiveAccessRequestNotice]:
    out: list[AdaptiveAccessRequestNotice] = []
    for item in items:
        derived = new_adaptive_access_request_notice(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def classify_adaptive_access_request_notice_extra(item: AdaptiveAccessRequestNotice) -> str:
    return adaptive_purpose_assignment_bucket(item.projected_value())
