"""Lenient retention targets: the record, its stores, views, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.consent_request.lenient_consent_schedule import LenientConsentSchedule
from acme_data.domains.governance.consent.consent_request.manual_consent_request import (
    normalize_manual_consent_request_code,
)
from acme_data.domains.governance.purpose.purpose_notice.adaptive_purpose_preference import (
    AdaptivePurposePreference,
)
from acme_data.domains.governance.purpose.purpose_notice.legacy_purpose_record import legacy_purpose_record_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientRetentionTargetStatus(StrEnum):
    """Where a lenient retention target is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LenientRetentionTarget:
    """A lenient retention target. Its code is unique within a tenant."""

    code: str
    name: str
    locale: str
    currency: str
    country: str
    grace_days: int
    external_ref: str
    sample_rate: float
    sequence: int
    expires_at: int
    status: LenientRetentionTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientRetentionTargetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LenientRetentionTargetStatus) -> bool:
        match self.status:
            case LenientRetentionTargetStatus.PROPOSED:
                return next_ == LenientRetentionTargetStatus.APPROVED or next_ == LenientRetentionTargetStatus.WITHDRAWN
            case LenientRetentionTargetStatus.APPROVED:
                return next_ == LenientRetentionTargetStatus.REJECTED or next_ == LenientRetentionTargetStatus.WITHDRAWN
            case LenientRetentionTargetStatus.REJECTED:
                return next_ == LenientRetentionTargetStatus.WITHDRAWN
        return False

    def move_to(self, next_: LenientRetentionTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient retention target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'lenient retention target'} {self.code}"

    def projected_load(self) -> float:
        return round(self.sample_rate * float(self.grace_days), 2)

    def copy(self) -> LenientRetentionTarget:
        return LenientRetentionTarget(
            code=self.code,
            name=self.name,
            locale=self.locale,
            currency=self.currency,
            country=self.country,
            grace_days=self.grace_days,
            external_ref=self.external_ref,
            sample_rate=self.sample_rate,
            sequence=self.sequence,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_lenient_retention_target(code: str, name: str) -> LenientRetentionTarget:
    """Starts a lenient retention target in status proposed."""
    return LenientRetentionTarget(
        code=code,
        name=name,
        locale="",
        currency="",
        country="",
        grace_days=0,
        external_ref="",
        sample_rate=0.0,
        sequence=0,
        expires_at=0,
        status=LenientRetentionTargetStatus.PROPOSED,
    )


class LenientRetentionTargetStore(Protocol):
    """Keeps lenient retention targets by code."""

    def find(self, code: str) -> LenientRetentionTarget | None: ...

    def save(self, item: LenientRetentionTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientRetentionTarget]: ...


@dataclass
class MemoryLenientRetentionTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientRetentionTarget]
    order: list[str]

    def find(self, code: str) -> LenientRetentionTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientRetentionTarget) -> None:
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

    def list(self) -> list[LenientRetentionTarget]:
        out: list[LenientRetentionTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_retention_target_store() -> LenientRetentionTargetStore:
    return MemoryLenientRetentionTargetStore(items={}, order=[])


@dataclass
class CachedLenientRetentionTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientRetentionTargetStore
    entries: dict[str, LenientRetentionTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientRetentionTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientRetentionTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientRetentionTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientRetentionTarget]:
        return self.inner.list()


def new_cached_lenient_retention_target_store(
    inner: MemoryLenientRetentionTargetStore,
    ttl: int,
    clock: Clock,
) -> LenientRetentionTargetStore:
    return CachedLenientRetentionTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientRetentionTargetQuery:
    """Selects lenient retention targets. Empty fields match all."""

    locale: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientRetentionTarget) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientRetentionTarget]) -> list[LenientRetentionTarget]:
        matched: list[LenientRetentionTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_retention_targets(
    store: LenientRetentionTargetStore,
    query: LenientRetentionTargetQuery,
) -> list[LenientRetentionTarget]:
    return query.apply(store.list())


@dataclass
class LenientRetentionTargetView:
    """How screens and exports show a lenient retention target."""

    code: str
    name_text: str
    locale: str
    currency_text: str
    country: str
    grace_days: str
    external_ref: str
    sample_rate: str
    sequence_text: str
    expires_at_text: str
    status_label: str


def to_lenient_retention_target_view(item: LenientRetentionTarget) -> LenientRetentionTargetView:
    return LenientRetentionTargetView(
        code=item.code,
        name_text=item.name,
        locale=item.locale,
        currency_text=item.currency,
        country=truncate(item.country, 120),
        grace_days=str(item.grace_days),
        external_ref=truncate(item.external_ref, 64),
        sample_rate=format(item.sample_rate, ".2f"),
        sequence_text=str(item.sequence),
        expires_at_text=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_retention_target_views(items: list[LenientRetentionTarget]) -> list[LenientRetentionTargetView]:
    views: list[LenientRetentionTargetView] = []
    for item in items:
        views.append(to_lenient_retention_target_view(item))
    return views


def sum_lenient_retention_target_view(view: LenientRetentionTargetView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_sample_rate = float(view.sample_rate)
    parsed_sequence = int(view.sequence_text)
    return float(parsed_grace_days) + parsed_sample_rate + float(parsed_sequence)


@dataclass
class LenientRetentionTargetReport:
    """Totals of lenient retention targets by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_lenient_retention_target_report(
    title: str,
    items: list[LenientRetentionTarget],
    clock: Clock,
) -> LenientRetentionTargetReport:
    groups: dict[str, list[LenientRetentionTarget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientRetentionTarget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return LenientRetentionTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_retention_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def probe_lenient_retention_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-retention-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_lenient_consent_schedules_for_target(items: list[LenientConsentSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_lenient_retention_targets_from_schedule(
    items: list[LenientConsentSchedule],
) -> list[LenientRetentionTarget]:
    out: list[LenientRetentionTarget] = []
    for item in items:
        derived = new_lenient_retention_target(item.code + "-copy", item.label())
        out.append(derived)
    return out


def split_lenient_retention_target(item: LenientRetentionTarget) -> str:
    return normalize_manual_consent_request_code(item.code)


def summarize_adaptive_purpose_preferences_for_target(items: list[AdaptivePurposePreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_lenient_retention_targets_from_preference(
    items: list[AdaptivePurposePreference],
) -> list[LenientRetentionTarget]:
    out: list[LenientRetentionTarget] = []
    for item in items:
        derived = new_lenient_retention_target(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def resolve_lenient_retention_target(item: LenientRetentionTarget) -> float:
    return legacy_purpose_record_weight(8, True)
