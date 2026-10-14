"""Capped domain claims: the record, its validation rules, stores, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.classification_baseline.global_classification_segment import (
    GlobalClassificationSegment,
    classify_global_classification_segment,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedDomainClaimStatus(StrEnum):
    """Where a capped domain claim is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedDomainClaim:
    """A capped domain claim. Its code is unique within a tenant."""

    code: str
    name: str
    summary: str
    row_count: int
    batch_size: int
    expires_at: int
    status: CappedDomainClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedDomainClaimStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedDomainClaimStatus) -> bool:
        match self.status:
            case CappedDomainClaimStatus.DRAFT:
                return next_ == CappedDomainClaimStatus.PENDING or next_ == CappedDomainClaimStatus.ACTIVE
            case CappedDomainClaimStatus.PENDING:
                return next_ == CappedDomainClaimStatus.SUSPENDED or next_ == CappedDomainClaimStatus.CLOSED
            case CappedDomainClaimStatus.ACTIVE:
                return next_ == CappedDomainClaimStatus.SUSPENDED or next_ == CappedDomainClaimStatus.CLOSED
            case CappedDomainClaimStatus.SUSPENDED:
                return next_ == CappedDomainClaimStatus.CLOSED
        return False

    def move_to(self, next_: CappedDomainClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped domain claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'capped domain claim'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.row_count) - float(self.batch_size), 2)

    def copy(self) -> CappedDomainClaim:
        return CappedDomainClaim(
            code=self.code,
            name=self.name,
            summary=self.summary,
            row_count=self.row_count,
            batch_size=self.batch_size,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_domain_claim(code: str, name: str) -> CappedDomainClaim:
    """Starts a capped domain claim in status draft."""
    return CappedDomainClaim(
        code=code,
        name=name,
        summary="",
        row_count=0,
        batch_size=0,
        expires_at=0,
        status=CappedDomainClaimStatus.DRAFT,
    )


class CappedDomainClaimRule(Protocol):
    """A rule a capped domain claim must pass. Check returns its problems, or none."""

    def check(self, item: CappedDomainClaim) -> list[str]: ...


@dataclass
class CappedDomainClaimRequiredCodeRule:
    message: str

    def check(self, item: CappedDomainClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedDomainClaimExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: CappedDomainClaim) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedDomainClaimRequiredNameRule:
    message: str

    def check(self, item: CappedDomainClaim) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedDomainClaimBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: CappedDomainClaim) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class CappedDomainClaimCodePrefixRule:
    prefix: str

    def check(self, item: CappedDomainClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedDomainClaimValidator:
    """Runs every rule of a capped domain claim."""

    rules: list[CappedDomainClaimRule]

    def validate(self, item: CappedDomainClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedDomainClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedDomainClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_domain_claim_validator() -> CappedDomainClaimValidator:
    return CappedDomainClaimValidator(
        rules=[CappedDomainClaimRequiredCodeRule(message="capped domain claim needs an entry"), CappedDomainClaimExpiresAtRangeRule(min=255, max=255), CappedDomainClaimRequiredNameRule(message="capped domain claim needs an entry"), CappedDomainClaimBatchSizeRangeRule(min=255, max=255), CappedDomainClaimCodePrefixRule(prefix="X")],
    )


class CappedDomainClaimStore(Protocol):
    """Keeps capped domain claims by code."""

    def find(self, code: str) -> CappedDomainClaim | None: ...

    def save(self, item: CappedDomainClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedDomainClaim]: ...


@dataclass
class MemoryCappedDomainClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedDomainClaim]
    order: list[str]

    def find(self, code: str) -> CappedDomainClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedDomainClaim) -> None:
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

    def list(self) -> list[CappedDomainClaim]:
        out: list[CappedDomainClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_domain_claim_store() -> CappedDomainClaimStore:
    return MemoryCappedDomainClaimStore(items={}, order=[])


@dataclass
class CachedCappedDomainClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedDomainClaimStore
    entries: dict[str, CappedDomainClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedDomainClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedDomainClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedDomainClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedDomainClaim]:
        return self.inner.list()


def new_cached_capped_domain_claim_store(
    inner: MemoryCappedDomainClaimStore,
    ttl: int,
    clock: Clock,
) -> CappedDomainClaimStore:
    return CachedCappedDomainClaimStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CappedDomainClaimQuery:
    """Selects capped domain claims. Empty fields match all."""

    name: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedDomainClaim) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedDomainClaim]) -> list[CappedDomainClaim]:
        matched: list[CappedDomainClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_domain_claims(
    store: CappedDomainClaimStore,
    query: CappedDomainClaimQuery,
) -> list[CappedDomainClaim]:
    return query.apply(store.list())


@dataclass
class CappedDomainClaimView:
    """How screens and exports show a capped domain claim."""

    code: str
    name_text: str
    summary_text: str
    row_count: str
    batch_size: str
    expires_at: str
    status_label: str


def to_capped_domain_claim_view(item: CappedDomainClaim) -> CappedDomainClaimView:
    return CappedDomainClaimView(
        code=truncate(item.code, 64),
        name_text=item.name,
        summary_text=truncate(item.summary, 64),
        row_count=str(item.row_count),
        batch_size=str(item.batch_size),
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_capped_domain_claim_views(items: list[CappedDomainClaim]) -> list[CappedDomainClaimView]:
    views: list[CappedDomainClaimView] = []
    for item in items:
        views.append(to_capped_domain_claim_view(item))
    return views


def sum_capped_domain_claim_view(view: CappedDomainClaimView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_batch_size = int(view.batch_size)
    parsed_expires_at = int(view.expires_at)
    return float(parsed_row_count) + float(parsed_batch_size) + float(parsed_expires_at)


@dataclass
class CappedDomainClaimReport:
    """Totals of capped domain claims by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_capped_domain_claim_report(
    title: str,
    items: list[CappedDomainClaim],
    clock: Clock,
) -> CappedDomainClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return CappedDomainClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def capped_domain_claim_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def capped_domain_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16278.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16278.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_global_classification_segments_for_claim(
    items: list[GlobalClassificationSegment],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_capped_domain_claims_from_segment(items: list[GlobalClassificationSegment]) -> list[CappedDomainClaim]:
    out: list[CappedDomainClaim] = []
    for item in items:
        derived = new_capped_domain_claim(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def reconcile_capped_domain_claim(item: CappedDomainClaim) -> str:
    return classify_global_classification_segment(item.weighted_value())
