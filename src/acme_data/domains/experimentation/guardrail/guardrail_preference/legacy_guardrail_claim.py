"""Legacy guardrail claims: the record, its stores, reports, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.strict_exposure_tier.batched_exposure_audit import (
    BatchedExposureAudit,
    normalize_batched_exposure_audit_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyGuardrailClaimStatus(StrEnum):
    """Where a legacy guardrail claim is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LegacyGuardrailClaim:
    """A legacy guardrail claim as the guardrail team keeps it."""

    code: str
    title: str
    description: str
    rate: float
    drift: float
    active: bool
    locale: str
    summary: str
    ends_at: int
    status: LegacyGuardrailClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyGuardrailClaimStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LegacyGuardrailClaimStatus) -> bool:
        match self.status:
            case LegacyGuardrailClaimStatus.PLANNED:
                match next_:
                    case LegacyGuardrailClaimStatus.SCHEDULED | LegacyGuardrailClaimStatus.CANCELLED:
                        return True
                return False
            case LegacyGuardrailClaimStatus.SCHEDULED:
                match next_:
                    case LegacyGuardrailClaimStatus.IN_PROGRESS | LegacyGuardrailClaimStatus.CANCELLED:
                        return True
                return False
            case LegacyGuardrailClaimStatus.IN_PROGRESS:
                match next_:
                    case LegacyGuardrailClaimStatus.COMPLETED | LegacyGuardrailClaimStatus.CANCELLED:
                        return True
                return False
            case LegacyGuardrailClaimStatus.COMPLETED:
                match next_:
                    case LegacyGuardrailClaimStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyGuardrailClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy guardrail claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_total(self) -> float:
        return round(self.drift + self.rate, 2)

    def copy(self) -> LegacyGuardrailClaim:
        return LegacyGuardrailClaim(
            code=self.code,
            title=self.title,
            description=self.description,
            rate=self.rate,
            drift=self.drift,
            active=self.active,
            locale=self.locale,
            summary=self.summary,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_legacy_guardrail_claim(code: str, title: str) -> LegacyGuardrailClaim:
    """Starts a legacy guardrail claim in status planned."""
    return LegacyGuardrailClaim(
        code=code,
        title=title,
        description="",
        rate=0.0,
        drift=0.0,
        active=False,
        locale="",
        summary="",
        ends_at=0,
        status=LegacyGuardrailClaimStatus.PLANNED,
    )


class LegacyGuardrailClaimStore(Protocol):
    """Keeps legacy guardrail claims by code."""

    def find(self, code: str) -> LegacyGuardrailClaim | None: ...

    def save(self, item: LegacyGuardrailClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyGuardrailClaim]: ...


@dataclass
class MemoryLegacyGuardrailClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyGuardrailClaim]
    order: list[str]

    def find(self, code: str) -> LegacyGuardrailClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyGuardrailClaim) -> None:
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

    def list(self) -> list[LegacyGuardrailClaim]:
        out: list[LegacyGuardrailClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_guardrail_claim_store() -> LegacyGuardrailClaimStore:
    return MemoryLegacyGuardrailClaimStore(items={}, order=[])


@dataclass
class CachedLegacyGuardrailClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyGuardrailClaimStore
    entries: dict[str, LegacyGuardrailClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyGuardrailClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyGuardrailClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyGuardrailClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyGuardrailClaim]:
        return self.inner.list()


def new_cached_legacy_guardrail_claim_store(
    inner: MemoryLegacyGuardrailClaimStore,
    ttl: int,
    clock: Clock,
) -> LegacyGuardrailClaimStore:
    return CachedLegacyGuardrailClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyGuardrailClaimQuery:
    """Selects legacy guardrail claims. Empty fields match all."""

    locale: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyGuardrailClaim) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyGuardrailClaim]) -> list[LegacyGuardrailClaim]:
        matched: list[LegacyGuardrailClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_guardrail_claims(
    store: LegacyGuardrailClaimStore,
    query: LegacyGuardrailClaimQuery,
) -> list[LegacyGuardrailClaim]:
    return query.apply(store.list())


@dataclass
class LegacyGuardrailClaimReport:
    """Totals of legacy guardrail claims by locale."""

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


def build_legacy_guardrail_claim_report(
    title: str,
    items: list[LegacyGuardrailClaim],
    clock: Clock,
) -> LegacyGuardrailClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return LegacyGuardrailClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_legacy_guardrail_claim_code(code: str) -> str:
    """Puts a legacy guardrail claim code in its canonical LGC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LGC-"):
        return clean
    return f"LGC-{clean.replace(' ', '-')}"


def legacy_guardrail_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.41
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_legacy_guardrail_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_batched_exposure_audits_for_claim(items: list[BatchedExposureAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_legacy_guardrail_claims_from_audit(items: list[BatchedExposureAudit]) -> list[LegacyGuardrailClaim]:
    out: list[LegacyGuardrailClaim] = []
    for item in items:
        derived = new_legacy_guardrail_claim(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def score_legacy_guardrail_claim(item: LegacyGuardrailClaim) -> str:
    return normalize_batched_exposure_audit_code(item.code)
