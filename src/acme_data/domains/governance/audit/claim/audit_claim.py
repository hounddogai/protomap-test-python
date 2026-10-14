"""Audit claims: the record, its validation rules, stores, views, workflow, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.targets.consent_target import ConsentTarget
from acme_data.domains.governance.consent.targets.tiered_consent_baseline import tiered_consent_baseline_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class AuditClaimStatus(StrEnum):
    """Where a audit claim is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AuditClaim:
    """The record of a audit claim and its current status."""

    code: str
    name: str
    sample_rate: float
    created_at: int
    reviewer: str
    status: AuditClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditClaimStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AuditClaimStatus) -> bool:
        match self.status:
            case AuditClaimStatus.REQUESTED:
                match next_:
                    case AuditClaimStatus.EXPIRED:
                        return True
                return False
            case AuditClaimStatus.GRANTED:
                return next_ == AuditClaimStatus.REVOKED or next_ == AuditClaimStatus.EXPIRED
            case AuditClaimStatus.REVOKED:
                return next_ == AuditClaimStatus.EXPIRED
        return False

    def move_to(self, next_: AuditClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_volume(self) -> float:
        return round(float(self.created_at) * self.sample_rate, 2)

    def copy(self) -> AuditClaim:
        return AuditClaim(
            code=self.code,
            name=self.name,
            sample_rate=self.sample_rate,
            created_at=self.created_at,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_audit_claim(code: str, name: str) -> AuditClaim:
    """Starts a audit claim in status requested."""
    return AuditClaim(
        code=code,
        name=name,
        sample_rate=0.0,
        created_at=0,
        reviewer="",
        status=AuditClaimStatus.REQUESTED,
    )


class AuditClaimRule(Protocol):
    """A rule a audit claim must pass. Check returns its problems, or none."""

    def check(self, item: AuditClaim) -> list[str]: ...


@dataclass
class AuditClaimRequiredCodeRule:
    message: str

    def check(self, item: AuditClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditClaimRequiredReviewerRule:
    message: str

    def check(self, item: AuditClaim) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditClaimRequiredNameRule:
    message: str

    def check(self, item: AuditClaim) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditClaimAllowedNameRule:
    allowed: list[str]

    def check(self, item: AuditClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is out of range"]
        return []


@dataclass
class AuditClaimValidator:
    """Runs every rule of a audit claim."""

    rules: list[AuditClaimRule]

    def validate(self, item: AuditClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AuditClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_claim_validator() -> AuditClaimValidator:
    return AuditClaimValidator(
        rules=[AuditClaimRequiredCodeRule(message="audit claim needs a value"), AuditClaimRequiredReviewerRule(message="audit claim needs a value"), AuditClaimRequiredNameRule(message="audit claim needs an entry"), AuditClaimAllowedNameRule(allowed=["weighted"])],
    )


class AuditClaimStore(Protocol):
    """Keeps audit claims by code."""

    def find(self, code: str) -> AuditClaim | None: ...

    def save(self, item: AuditClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AuditClaim]: ...


@dataclass
class MemoryAuditClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AuditClaim]
    order: list[str]

    def find(self, code: str) -> AuditClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AuditClaim) -> None:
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

    def list(self) -> list[AuditClaim]:
        out: list[AuditClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_audit_claim_store() -> AuditClaimStore:
    return MemoryAuditClaimStore(items={}, order=[])


@dataclass
class CachedAuditClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAuditClaimStore
    entries: dict[str, AuditClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AuditClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AuditClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AuditClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AuditClaim]:
        return self.inner.list()


def new_cached_audit_claim_store(inner: MemoryAuditClaimStore, ttl: int, clock: Clock) -> AuditClaimStore:
    return CachedAuditClaimStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AuditClaimQuery:
    """Selects audit claims. Empty fields match all."""

    name: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: AuditClaim) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AuditClaim]) -> list[AuditClaim]:
        matched: list[AuditClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_audit_claims(store: AuditClaimStore, query: AuditClaimQuery) -> list[AuditClaim]:
    return query.apply(store.list())


@dataclass
class AuditClaimView:
    """How screens and exports show a audit claim."""

    code: str
    name: str
    sample_rate_text: str
    created_at_text: str
    reviewer_text: str
    status_label: str


def to_audit_claim_view(item: AuditClaim) -> AuditClaimView:
    return AuditClaimView(
        code=truncate(item.code, 40),
        name=item.name,
        sample_rate_text=format(item.sample_rate, ".2f"),
        created_at_text=str(item.created_at),
        reviewer_text=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_audit_claim_views(items: list[AuditClaim]) -> list[AuditClaimView]:
    views: list[AuditClaimView] = []
    for item in items:
        views.append(to_audit_claim_view(item))
    return views


def sum_audit_claim_view(view: AuditClaimView) -> float:
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_created_at = int(view.created_at_text)
    return parsed_sample_rate + float(parsed_created_at)


@dataclass
class AuditClaimService:
    """Moves audit claims through their life cycle and keeps a journal of what it did."""

    store: AuditClaimStore
    validator: AuditClaimValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(AuditClaimStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AuditClaimStatus.EXPIRED)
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


def new_audit_claim_service(store: AuditClaimStore, clock: Clock) -> AuditClaimService:
    return AuditClaimService(store=store, validator=default_audit_claim_validator(), clock=clock, journal=[])


def normalize_audit_claim_code(code: str) -> str:
    """Puts a audit claim code in its canonical AC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AC-"):
        return clean
    return f"AC-{clean.replace(' ', '-')}"


def probe_audit_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("audit-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_consent_targets_for_claim(items: list[ConsentTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_audit_claims_from_target(items: list[ConsentTarget]) -> list[AuditClaim]:
    out: list[AuditClaim] = []
    for item in items:
        derived = new_audit_claim(item.code + "-draft", item.label())
        out.append(derived)
    return out


def normalize_audit_claim(item: AuditClaim) -> float:
    return tiered_consent_baseline_weight(1, True)
