"""Consent claims: the record, its validation rules, stores, views, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.assignment.audit_assignment import classify_audit_assignment
from acme_data.domains.governance.audit.assignment.audit_score import AuditScore
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ConsentClaimStatus(StrEnum):
    """Where a consent claim is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ConsentClaim:
    """A consent claim as the consent team keeps it."""

    code: str
    label: str
    segment: str
    owner_id: str
    created_at: int
    reviewer: str
    amount: float
    status: ConsentClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentClaimStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ConsentClaimStatus) -> bool:
        match self.status:
            case ConsentClaimStatus.OPEN:
                match next_:
                    case ConsentClaimStatus.REOPENED:
                        return True
                return False
            case ConsentClaimStatus.IN_REVIEW:
                return next_ == ConsentClaimStatus.REOPENED or next_ == ConsentClaimStatus.ARCHIVED
            case ConsentClaimStatus.RESOLVED:
                match next_:
                    case ConsentClaimStatus.REOPENED | ConsentClaimStatus.ARCHIVED:
                        return True
                return False
            case ConsentClaimStatus.REOPENED:
                return next_ == ConsentClaimStatus.ARCHIVED
        return False

    def move_to(self, next_: ConsentClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'consent claim'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.created_at) + self.amount, 2)

    def copy(self) -> ConsentClaim:
        return ConsentClaim(
            code=self.code,
            label=self.label,
            segment=self.segment,
            owner_id=self.owner_id,
            created_at=self.created_at,
            reviewer=self.reviewer,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_consent_claim(code: str, label: str) -> ConsentClaim:
    """Starts a consent claim in status open."""
    return ConsentClaim(
        code=code,
        label=label,
        segment="",
        owner_id="",
        created_at=0,
        reviewer="",
        amount=0.0,
        status=ConsentClaimStatus.OPEN,
    )


class ConsentClaimRule(Protocol):
    """A rule a consent claim must pass. Check returns its problems, or none."""

    def check(self, item: ConsentClaim) -> list[str]: ...


@dataclass
class ConsentClaimRequiredLabelRule:
    message: str

    def check(self, item: ConsentClaim) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentClaimLabelLengthRule:
    max_length: int

    def check(self, item: ConsentClaim) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentClaimAmountRangeRule:
    min: float
    max: float

    def check(self, item: ConsentClaim) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class ConsentClaimCodePrefixRule:
    prefix: str

    def check(self, item: ConsentClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConsentClaimValidator:
    """Runs every rule of a consent claim."""

    rules: list[ConsentClaimRule]

    def validate(self, item: ConsentClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsentClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsentClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consent_claim_validator() -> ConsentClaimValidator:
    return ConsentClaimValidator(
        rules=[ConsentClaimRequiredLabelRule(message="consent claim needs an entry"), ConsentClaimLabelLengthRule(max_length=64), ConsentClaimAmountRangeRule(min=7.8, max=1182.7), ConsentClaimCodePrefixRule(prefix="ACM")],
    )


class ConsentClaimStore(Protocol):
    """Keeps consent claims by code."""

    def find(self, code: str) -> ConsentClaim | None: ...

    def save(self, item: ConsentClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsentClaim]: ...


@dataclass
class MemoryConsentClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsentClaim]
    order: list[str]

    def find(self, code: str) -> ConsentClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsentClaim) -> None:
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

    def list(self) -> list[ConsentClaim]:
        out: list[ConsentClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consent_claim_store() -> ConsentClaimStore:
    return MemoryConsentClaimStore(items={}, order=[])


@dataclass
class CachedConsentClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsentClaimStore
    entries: dict[str, ConsentClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsentClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsentClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsentClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsentClaim]:
        return self.inner.list()


def new_cached_consent_claim_store(inner: MemoryConsentClaimStore, ttl: int, clock: Clock) -> ConsentClaimStore:
    return CachedConsentClaimStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsentClaimQuery:
    """Selects consent claims. Empty fields match all."""

    segment: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ConsentClaim) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsentClaim]) -> list[ConsentClaim]:
        matched: list[ConsentClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consent_claims(store: ConsentClaimStore, query: ConsentClaimQuery) -> list[ConsentClaim]:
    return query.apply(store.list())


@dataclass
class ConsentClaimView:
    """How screens and exports show a consent claim."""

    code_text: str
    label: str
    segment: str
    owner_id: str
    created_at: str
    reviewer: str
    amount_text: str
    status_label: str


def to_consent_claim_view(item: ConsentClaim) -> ConsentClaimView:
    return ConsentClaimView(
        code_text=item.code,
        label=item.label,
        segment=item.segment,
        owner_id=item.owner_id,
        created_at=str(item.created_at),
        reviewer=item.reviewer,
        amount_text=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_consent_claim_views(items: list[ConsentClaim]) -> list[ConsentClaimView]:
    views: list[ConsentClaimView] = []
    for item in items:
        views.append(to_consent_claim_view(item))
    return views


def sum_consent_claim_view(view: ConsentClaimView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_amount = float(view.amount_text)
    return float(parsed_created_at) + parsed_amount


def consent_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def consent_claim_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_audit_scores_for_claim(items: list[AuditScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_consent_claims_from_score(items: list[AuditScore]) -> list[ConsentClaim]:
    out: list[ConsentClaim] = []
    for item in items:
        derived = new_consent_claim(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def merge_consent_claim(item: ConsentClaim) -> str:
    return classify_audit_assignment(item.weighted_value())
