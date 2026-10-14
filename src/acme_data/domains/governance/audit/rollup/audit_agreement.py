"""Audit agreements: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class AuditAgreementStatus(StrEnum):
    """Where a audit agreement is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AuditAgreement:
    """The record of a audit agreement and its current status."""

    code: str
    name: str
    revision: int
    ratio: float
    null_ratio: float
    partition: str
    job_id: str
    region: str
    category: str
    status: AuditAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditAgreementStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AuditAgreementStatus) -> bool:
        match self.status:
            case AuditAgreementStatus.OPEN:
                return next_ == AuditAgreementStatus.ARCHIVED
            case AuditAgreementStatus.IN_REVIEW:
                match next_:
                    case AuditAgreementStatus.RESOLVED | AuditAgreementStatus.REOPENED:
                        return True
                return False
            case AuditAgreementStatus.RESOLVED:
                return next_ == AuditAgreementStatus.REOPENED or next_ == AuditAgreementStatus.ARCHIVED
            case AuditAgreementStatus.REOPENED:
                return next_ == AuditAgreementStatus.ARCHIVED
        return False

    def move_to(self, next_: AuditAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'audit agreement'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.revision) + self.null_ratio, 2)

    def copy(self) -> AuditAgreement:
        return AuditAgreement(
            code=self.code,
            name=self.name,
            revision=self.revision,
            ratio=self.ratio,
            null_ratio=self.null_ratio,
            partition=self.partition,
            job_id=self.job_id,
            region=self.region,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_audit_agreement(code: str, name: str) -> AuditAgreement:
    """Starts a audit agreement in status open."""
    return AuditAgreement(
        code=code,
        name=name,
        revision=0,
        ratio=0.0,
        null_ratio=0.0,
        partition="",
        job_id="",
        region="",
        category="",
        status=AuditAgreementStatus.OPEN,
    )


class AuditAgreementRule(Protocol):
    """A rule a audit agreement must pass. Check returns its problems, or none."""

    def check(self, item: AuditAgreement) -> list[str]: ...


@dataclass
class AuditAgreementAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: AuditAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is inconsistent"]
        return []


@dataclass
class AuditAgreementPartitionLengthRule:
    max_length: int

    def check(self, item: AuditAgreement) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditAgreementCodeLengthRule:
    max_length: int

    def check(self, item: AuditAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditAgreementRequiredJobIdRule:
    message: str

    def check(self, item: AuditAgreement) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditAgreementRequiredPartitionRule:
    message: str

    def check(self, item: AuditAgreement) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditAgreementValidator:
    """Runs every rule of a audit agreement."""

    rules: list[AuditAgreementRule]

    def validate(self, item: AuditAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AuditAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_agreement_validator() -> AuditAgreementValidator:
    return AuditAgreementValidator(
        rules=[AuditAgreementAllowedCategoryRule(allowed=["capped", "regional"]), AuditAgreementPartitionLengthRule(max_length=255), AuditAgreementCodeLengthRule(max_length=1000), AuditAgreementRequiredJobIdRule(message="audit agreement needs a value"), AuditAgreementRequiredPartitionRule(message="audit agreement needs an entry")],
    )


class AuditAgreementStore(Protocol):
    """Keeps audit agreements by code."""

    def find(self, code: str) -> AuditAgreement | None: ...

    def save(self, item: AuditAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AuditAgreement]: ...


@dataclass
class MemoryAuditAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AuditAgreement]
    order: list[str]

    def find(self, code: str) -> AuditAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AuditAgreement) -> None:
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

    def list(self) -> list[AuditAgreement]:
        out: list[AuditAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_audit_agreement_store() -> AuditAgreementStore:
    return MemoryAuditAgreementStore(items={}, order=[])


@dataclass
class CachedAuditAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAuditAgreementStore
    entries: dict[str, AuditAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AuditAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AuditAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AuditAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AuditAgreement]:
        return self.inner.list()


def new_cached_audit_agreement_store(
    inner: MemoryAuditAgreementStore,
    ttl: int,
    clock: Clock,
) -> AuditAgreementStore:
    return CachedAuditAgreementStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AuditAgreementQuery:
    """Selects audit agreements. Empty fields match all."""

    region: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: AuditAgreement) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AuditAgreement]) -> list[AuditAgreement]:
        matched: list[AuditAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_audit_agreements(store: AuditAgreementStore, query: AuditAgreementQuery) -> list[AuditAgreement]:
    return query.apply(store.list())


@dataclass
class AuditAgreementCoordinator:
    """Moves audit agreements through their life cycle and keeps a journal of what it did."""

    store: AuditAgreementStore
    validator: AuditAgreementValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(AuditAgreementStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AuditAgreementStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_audit_agreement_coordinator(store: AuditAgreementStore, clock: Clock) -> AuditAgreementCoordinator:
    return AuditAgreementCoordinator(
        store=store,
        validator=default_audit_agreement_validator(),
        clock=clock,
        journal=[],
    )


def probe_audit_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("audit-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def audit_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
