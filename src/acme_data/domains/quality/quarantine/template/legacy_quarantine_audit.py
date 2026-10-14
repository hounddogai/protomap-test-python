"""Legacy quarantine audits: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class LegacyQuarantineAuditStatus(StrEnum):
    """Where a legacy quarantine audit is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LegacyQuarantineAudit:
    """A legacy quarantine audit. Its code is unique within a tenant."""

    code: str
    label: str
    updated_at: int
    channel: str
    ratio: float
    category: str
    reviewer: str
    status: LegacyQuarantineAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyQuarantineAuditStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyQuarantineAuditStatus) -> bool:
        match self.status:
            case LegacyQuarantineAuditStatus.CREATED:
                match next_:
                    case LegacyQuarantineAuditStatus.VALIDATED | LegacyQuarantineAuditStatus.RETIRED:
                        return True
                return False
            case LegacyQuarantineAuditStatus.VALIDATED:
                match next_:
                    case LegacyQuarantineAuditStatus.PUBLISHED | LegacyQuarantineAuditStatus.RETIRED:
                        return True
                return False
            case LegacyQuarantineAuditStatus.PUBLISHED:
                return next_ == LegacyQuarantineAuditStatus.RETIRED
        return False

    def move_to(self, next_: LegacyQuarantineAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy quarantine audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_load(self) -> float:
        return round(float(self.updated_at) - self.ratio, 2)

    def copy(self) -> LegacyQuarantineAudit:
        return LegacyQuarantineAudit(
            code=self.code,
            label=self.label,
            updated_at=self.updated_at,
            channel=self.channel,
            ratio=self.ratio,
            category=self.category,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_legacy_quarantine_audit(code: str, label: str) -> LegacyQuarantineAudit:
    """Starts a legacy quarantine audit in status created."""
    return LegacyQuarantineAudit(
        code=code,
        label=label,
        updated_at=0,
        channel="",
        ratio=0.0,
        category="",
        reviewer="",
        status=LegacyQuarantineAuditStatus.CREATED,
    )


class LegacyQuarantineAuditRule(Protocol):
    """A rule a legacy quarantine audit must pass. Check returns its problems, or none."""

    def check(self, item: LegacyQuarantineAudit) -> list[str]: ...


@dataclass
class LegacyQuarantineAuditRequiredLabelRule:
    message: str

    def check(self, item: LegacyQuarantineAudit) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyQuarantineAuditAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LegacyQuarantineAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class LegacyQuarantineAuditLabelLengthRule:
    max_length: int

    def check(self, item: LegacyQuarantineAudit) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyQuarantineAuditCodePrefixRule:
    prefix: str

    def check(self, item: LegacyQuarantineAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyQuarantineAuditValidator:
    """Runs every rule of a legacy quarantine audit."""

    rules: list[LegacyQuarantineAuditRule]

    def validate(self, item: LegacyQuarantineAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyQuarantineAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyQuarantineAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_quarantine_audit_validator() -> LegacyQuarantineAuditValidator:
    return LegacyQuarantineAuditValidator(
        rules=[LegacyQuarantineAuditRequiredLabelRule(message="legacy quarantine audit needs an entry"), LegacyQuarantineAuditAllowedCodeRule(allowed=["global"]), LegacyQuarantineAuditLabelLengthRule(max_length=64), LegacyQuarantineAuditCodePrefixRule(prefix="REF")],
    )


class LegacyQuarantineAuditStore(Protocol):
    """Keeps legacy quarantine audits by code."""

    def find(self, code: str) -> LegacyQuarantineAudit | None: ...

    def save(self, item: LegacyQuarantineAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyQuarantineAudit]: ...


@dataclass
class MemoryLegacyQuarantineAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyQuarantineAudit]
    order: list[str]

    def find(self, code: str) -> LegacyQuarantineAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyQuarantineAudit) -> None:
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

    def list(self) -> list[LegacyQuarantineAudit]:
        out: list[LegacyQuarantineAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_quarantine_audit_store() -> LegacyQuarantineAuditStore:
    return MemoryLegacyQuarantineAuditStore(items={}, order=[])


@dataclass
class CachedLegacyQuarantineAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyQuarantineAuditStore
    entries: dict[str, LegacyQuarantineAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyQuarantineAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyQuarantineAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyQuarantineAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyQuarantineAudit]:
        return self.inner.list()


def new_cached_legacy_quarantine_audit_store(
    inner: MemoryLegacyQuarantineAuditStore,
    ttl: int,
    clock: Clock,
) -> LegacyQuarantineAuditStore:
    return CachedLegacyQuarantineAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyQuarantineAuditQuery:
    """Selects legacy quarantine audits. Empty fields match all."""

    channel: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyQuarantineAudit) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyQuarantineAudit]) -> list[LegacyQuarantineAudit]:
        matched: list[LegacyQuarantineAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_quarantine_audits(
    store: LegacyQuarantineAuditStore,
    query: LegacyQuarantineAuditQuery,
) -> list[LegacyQuarantineAudit]:
    return query.apply(store.list())


@dataclass
class LegacyQuarantineAuditCoordinator:
    """Moves legacy quarantine audits through their life cycle and keeps a journal of what it did."""

    store: LegacyQuarantineAuditStore
    validator: LegacyQuarantineAuditValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy quarantine audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyQuarantineAuditStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy quarantine audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyQuarantineAuditStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_legacy_quarantine_audit_coordinator(
    store: LegacyQuarantineAuditStore,
    clock: Clock,
) -> LegacyQuarantineAuditCoordinator:
    return LegacyQuarantineAuditCoordinator(
        store=store,
        validator=default_legacy_quarantine_audit_validator(),
        clock=clock,
        journal=[],
    )


def classify_legacy_quarantine_audit(score: float) -> str:
    """Names the band a legacy quarantine audit score falls in."""
    if score < 4.4:
        return "minimal"
    if score < 16.6:
        return "critical"
    if score < 17.6:
        return "watch"
    if score < 95.8:
        return "ok"
    return "medium"


def legacy_quarantine_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
