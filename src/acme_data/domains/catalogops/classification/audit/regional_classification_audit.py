"""Regional classification audits: the record, its stores, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.audit.certification_audit import (
    CertificationAudit,
    classify_certification_audit,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class RegionalClassificationAuditStatus(StrEnum):
    """Where a regional classification audit is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RegionalClassificationAudit:
    """A regional classification audit. Its code is unique within a tenant."""

    code: str
    name: str
    currency: str
    budget: float
    country: str
    minimum: float
    status: RegionalClassificationAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalClassificationAuditStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RegionalClassificationAuditStatus) -> bool:
        match self.status:
            case RegionalClassificationAuditStatus.OPEN:
                match next_:
                    case RegionalClassificationAuditStatus.RESOLVED | RegionalClassificationAuditStatus.ARCHIVED:
                        return True
                return False
            case RegionalClassificationAuditStatus.IN_REVIEW:
                return next_ == RegionalClassificationAuditStatus.REOPENED
            case RegionalClassificationAuditStatus.RESOLVED:
                match next_:
                    case RegionalClassificationAuditStatus.REOPENED:
                        return True
                return False
            case RegionalClassificationAuditStatus.REOPENED:
                match next_:
                    case RegionalClassificationAuditStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalClassificationAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional classification audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'regional classification audit'} {self.code}"

    def adjusted_load(self) -> float:
        return round(self.budget + self.minimum, 2)

    def copy(self) -> RegionalClassificationAudit:
        return RegionalClassificationAudit(
            code=self.code,
            name=self.name,
            currency=self.currency,
            budget=self.budget,
            country=self.country,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_regional_classification_audit(code: str, name: str) -> RegionalClassificationAudit:
    """Starts a regional classification audit in status open."""
    return RegionalClassificationAudit(
        code=code,
        name=name,
        currency="",
        budget=0.0,
        country="",
        minimum=0.0,
        status=RegionalClassificationAuditStatus.OPEN,
    )


class RegionalClassificationAuditStore(Protocol):
    """Keeps regional classification audits by code."""

    def find(self, code: str) -> RegionalClassificationAudit | None: ...

    def save(self, item: RegionalClassificationAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalClassificationAudit]: ...


@dataclass
class MemoryRegionalClassificationAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalClassificationAudit]
    order: list[str]

    def find(self, code: str) -> RegionalClassificationAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalClassificationAudit) -> None:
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

    def list(self) -> list[RegionalClassificationAudit]:
        out: list[RegionalClassificationAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_classification_audit_store() -> RegionalClassificationAuditStore:
    return MemoryRegionalClassificationAuditStore(items={}, order=[])


@dataclass
class CachedRegionalClassificationAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalClassificationAuditStore
    entries: dict[str, RegionalClassificationAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalClassificationAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalClassificationAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalClassificationAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalClassificationAudit]:
        return self.inner.list()


def new_cached_regional_classification_audit_store(
    inner: MemoryRegionalClassificationAuditStore,
    ttl: int,
    clock: Clock,
) -> RegionalClassificationAuditStore:
    return CachedRegionalClassificationAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalClassificationAuditQuery:
    """Selects regional classification audits. Empty fields match all."""

    country: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalClassificationAudit) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalClassificationAudit]) -> list[RegionalClassificationAudit]:
        matched: list[RegionalClassificationAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_classification_audits(
    store: RegionalClassificationAuditStore,
    query: RegionalClassificationAuditQuery,
) -> list[RegionalClassificationAudit]:
    return query.apply(store.list())


@dataclass
class RegionalClassificationAuditView:
    """How screens and exports show a regional classification audit."""

    code: str
    name: str
    currency_text: str
    budget: str
    country: str
    minimum: str
    status_label: str


def to_regional_classification_audit_view(item: RegionalClassificationAudit) -> RegionalClassificationAuditView:
    return RegionalClassificationAuditView(
        code=item.code,
        name=item.name,
        currency_text=item.currency,
        budget=format(item.budget, ".2f"),
        country=item.country,
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_classification_audit_views(
    items: list[RegionalClassificationAudit],
) -> list[RegionalClassificationAuditView]:
    views: list[RegionalClassificationAuditView] = []
    for item in items:
        views.append(to_regional_classification_audit_view(item))
    return views


def sum_regional_classification_audit_view(view: RegionalClassificationAuditView) -> float:
    parsed_budget = float(view.budget)
    parsed_minimum = float(view.minimum)
    return parsed_budget + parsed_minimum


def regional_classification_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def regional_classification_audit_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_certification_audits_for_audit(items: list[CertificationAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_regional_classification_audits_from_audit(
    items: list[CertificationAudit],
) -> list[RegionalClassificationAudit]:
    out: list[RegionalClassificationAudit] = []
    for item in items:
        derived = new_regional_classification_audit(item.code + "-next", item.label())
        out.append(derived)
    return out


def plan_regional_classification_audit(item: RegionalClassificationAudit) -> str:
    return classify_certification_audit(item.adjusted_load())
