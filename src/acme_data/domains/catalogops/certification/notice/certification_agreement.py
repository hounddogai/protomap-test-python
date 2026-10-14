"""Certification agreements: the record, its stores, reports, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.reservation.tag_policy_quota import (
    TagPolicyQuota,
    tag_policy_quota_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CertificationAgreementStatus(StrEnum):
    """Where a certification agreement is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CertificationAgreement:
    """The record of a certification agreement and its current status."""

    code: str
    title: str
    grace_days: int
    currency: str
    category: str
    floor_value: float
    status: CertificationAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationAgreementStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CertificationAgreementStatus) -> bool:
        match self.status:
            case CertificationAgreementStatus.DRAFT:
                match next_:
                    case CertificationAgreementStatus.PENDING | CertificationAgreementStatus.SUSPENDED:
                        return True
                return False
            case CertificationAgreementStatus.PENDING:
                return next_ == CertificationAgreementStatus.ACTIVE
            case CertificationAgreementStatus.ACTIVE:
                match next_:
                    case CertificationAgreementStatus.CLOSED:
                        return True
                return False
            case CertificationAgreementStatus.SUSPENDED:
                match next_:
                    case CertificationAgreementStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: CertificationAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_value(self) -> float:
        return round(self.floor_value * float(self.grace_days), 2)

    def copy(self) -> CertificationAgreement:
        return CertificationAgreement(
            code=self.code,
            title=self.title,
            grace_days=self.grace_days,
            currency=self.currency,
            category=self.category,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_certification_agreement(code: str, title: str) -> CertificationAgreement:
    """Starts a certification agreement in status draft."""
    return CertificationAgreement(
        code=code,
        title=title,
        grace_days=0,
        currency="",
        category="",
        floor_value=0.0,
        status=CertificationAgreementStatus.DRAFT,
    )


class CertificationAgreementStore(Protocol):
    """Keeps certification agreements by code."""

    def find(self, code: str) -> CertificationAgreement | None: ...

    def save(self, item: CertificationAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationAgreement]: ...


@dataclass
class MemoryCertificationAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationAgreement]
    order: list[str]

    def find(self, code: str) -> CertificationAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationAgreement) -> None:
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

    def list(self) -> list[CertificationAgreement]:
        out: list[CertificationAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_agreement_store() -> CertificationAgreementStore:
    return MemoryCertificationAgreementStore(items={}, order=[])


@dataclass
class CachedCertificationAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationAgreementStore
    entries: dict[str, CertificationAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationAgreement]:
        return self.inner.list()


def new_cached_certification_agreement_store(
    inner: MemoryCertificationAgreementStore,
    ttl: int,
    clock: Clock,
) -> CertificationAgreementStore:
    return CachedCertificationAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CertificationAgreementQuery:
    """Selects certification agreements. Empty fields match all."""

    category: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationAgreement) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationAgreement]) -> list[CertificationAgreement]:
        matched: list[CertificationAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_agreements(
    store: CertificationAgreementStore,
    query: CertificationAgreementQuery,
) -> list[CertificationAgreement]:
    return query.apply(store.list())


@dataclass
class CertificationAgreementReport:
    """Totals of certification agreements by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_certification_agreement_report(
    title: str,
    items: list[CertificationAgreement],
    clock: Clock,
) -> CertificationAgreementReport:
    groups: dict[str, list[CertificationAgreement]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CertificationAgreement] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return CertificationAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_certification_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("certification-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_certification_agreement_code(code: str) -> str:
    """Puts a certification agreement code in its canonical CA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CA-"):
        return clean
    return f"CA-{clean.replace(' ', '-')}"


def summarize_tag_policy_quotas_for_agreement(items: list[TagPolicyQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_certification_agreements_from_quota(items: list[TagPolicyQuota]) -> list[CertificationAgreement]:
    out: list[CertificationAgreement] = []
    for item in items:
        derived = new_certification_agreement(item.code + "-copy", item.label())
        out.append(derived)
    return out


def compute_certification_agreement(item: CertificationAgreement) -> float:
    return tag_policy_quota_weight(1, True)
