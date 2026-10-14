"""Scheduled audit agreements: the record, its stores, views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.retention.schedule.lenient_retention_schedule import LenientRetentionSchedule
from acme_data.domains.governance.retention.schedule.retention_claim import retention_claim_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ScheduledAuditAgreementStatus(StrEnum):
    """Where a scheduled audit agreement is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledAuditAgreement:
    """One scheduled audit agreement, with what the planners need to act on it."""

    code: str
    name: str
    feature_name: str
    dataset_id: str
    channel: str
    locale: str
    approved: bool
    capacity: int
    status: ScheduledAuditAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledAuditAgreementStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledAuditAgreementStatus) -> bool:
        match self.status:
            case ScheduledAuditAgreementStatus.REQUESTED:
                return next_ == ScheduledAuditAgreementStatus.GRANTED or next_ == ScheduledAuditAgreementStatus.EXPIRED
            case ScheduledAuditAgreementStatus.GRANTED:
                return next_ == ScheduledAuditAgreementStatus.EXPIRED
            case ScheduledAuditAgreementStatus.REVOKED:
                return next_ == ScheduledAuditAgreementStatus.EXPIRED
        return False

    def move_to(self, next_: ScheduledAuditAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled audit agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return float(self.capacity)

    def copy(self) -> ScheduledAuditAgreement:
        return ScheduledAuditAgreement(
            code=self.code,
            name=self.name,
            feature_name=self.feature_name,
            dataset_id=self.dataset_id,
            channel=self.channel,
            locale=self.locale,
            approved=self.approved,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_scheduled_audit_agreement(code: str, name: str) -> ScheduledAuditAgreement:
    """Starts a scheduled audit agreement in status requested."""
    return ScheduledAuditAgreement(
        code=code,
        name=name,
        feature_name="",
        dataset_id="",
        channel="",
        locale="",
        approved=False,
        capacity=0,
        status=ScheduledAuditAgreementStatus.REQUESTED,
    )


class ScheduledAuditAgreementStore(Protocol):
    """Keeps scheduled audit agreements by code."""

    def find(self, code: str) -> ScheduledAuditAgreement | None: ...

    def save(self, item: ScheduledAuditAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledAuditAgreement]: ...


@dataclass
class MemoryScheduledAuditAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledAuditAgreement]
    order: list[str]

    def find(self, code: str) -> ScheduledAuditAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledAuditAgreement) -> None:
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

    def list(self) -> list[ScheduledAuditAgreement]:
        out: list[ScheduledAuditAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_audit_agreement_store() -> ScheduledAuditAgreementStore:
    return MemoryScheduledAuditAgreementStore(items={}, order=[])


@dataclass
class CachedScheduledAuditAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledAuditAgreementStore
    entries: dict[str, ScheduledAuditAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledAuditAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledAuditAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledAuditAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledAuditAgreement]:
        return self.inner.list()


def new_cached_scheduled_audit_agreement_store(
    inner: MemoryScheduledAuditAgreementStore,
    ttl: int,
    clock: Clock,
) -> ScheduledAuditAgreementStore:
    return CachedScheduledAuditAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledAuditAgreementQuery:
    """Selects scheduled audit agreements. Empty fields match all."""

    channel: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledAuditAgreement) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledAuditAgreement]) -> list[ScheduledAuditAgreement]:
        matched: list[ScheduledAuditAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_audit_agreements(
    store: ScheduledAuditAgreementStore,
    query: ScheduledAuditAgreementQuery,
) -> list[ScheduledAuditAgreement]:
    return query.apply(store.list())


@dataclass
class ScheduledAuditAgreementView:
    """How screens and exports show a scheduled audit agreement."""

    code_text: str
    name: str
    feature_name: str
    dataset_id_text: str
    channel: str
    locale: str
    approved: str
    capacity_text: str
    status_label: str


def to_scheduled_audit_agreement_view(item: ScheduledAuditAgreement) -> ScheduledAuditAgreementView:
    return ScheduledAuditAgreementView(
        code_text=item.code,
        name=item.name,
        feature_name=item.feature_name,
        dataset_id_text=item.dataset_id,
        channel=truncate(item.channel, 120),
        locale=item.locale,
        approved=f"{item.approved}",
        capacity_text=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_audit_agreement_views(items: list[ScheduledAuditAgreement]) -> list[ScheduledAuditAgreementView]:
    views: list[ScheduledAuditAgreementView] = []
    for item in items:
        views.append(to_scheduled_audit_agreement_view(item))
    return views


def sum_scheduled_audit_agreement_view(view: ScheduledAuditAgreementView) -> float:
    parsed_capacity = int(view.capacity_text)
    return float(parsed_capacity)


def classify_scheduled_audit_agreement(score: float) -> str:
    """Names the band a scheduled audit agreement score falls in."""
    if score < 23.2:
        return "elevated"
    if score < 63.3:
        return "critical"
    if score < 94.7:
        return "ok"
    return "watch"


def scheduled_audit_agreement_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_lenient_retention_schedules_for_agreement(items: list[LenientRetentionSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_scheduled_audit_agreements_from_schedule(
    items: list[LenientRetentionSchedule],
) -> list[ScheduledAuditAgreement]:
    out: list[ScheduledAuditAgreement] = []
    for item in items:
        derived = new_scheduled_audit_agreement(item.code + "-plan", item.label())
        out.append(derived)
    return out


def derive_scheduled_audit_agreement(item: ScheduledAuditAgreement) -> float:
    return retention_claim_weight(7, True)
