"""Legacy warehouse credit claims: the record, its validation rules, stores, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.override_item.warehouse_credit_manifest import (
    WarehouseCreditManifest,
)
from acme_data.domains.costops.warehouse_credit.override_item.warehouse_credit_target import (
    warehouse_credit_target_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyWarehouseCreditClaimStatus(StrEnum):
    """Where a legacy warehouse credit claim is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LegacyWarehouseCreditClaim:
    """A legacy warehouse credit claim. Its code is unique within a tenant."""

    code: str
    label: str
    maximum: float
    ends_at: int
    notes: str
    owner_id: str
    pinned: bool
    amount: float
    tags: list[str]
    attempts: int
    status: LegacyWarehouseCreditClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyWarehouseCreditClaimStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LegacyWarehouseCreditClaimStatus) -> bool:
        match self.status:
            case LegacyWarehouseCreditClaimStatus.IDLE:
                match next_:
                    case LegacyWarehouseCreditClaimStatus.WARMING | LegacyWarehouseCreditClaimStatus.READY:
                        return True
                return False
            case LegacyWarehouseCreditClaimStatus.WARMING:
                match next_:
                    case LegacyWarehouseCreditClaimStatus.READY | LegacyWarehouseCreditClaimStatus.STOPPED:
                        return True
                return False
            case LegacyWarehouseCreditClaimStatus.READY:
                return next_ == LegacyWarehouseCreditClaimStatus.DRAINING
            case LegacyWarehouseCreditClaimStatus.DRAINING:
                return next_ == LegacyWarehouseCreditClaimStatus.STOPPED
        return False

    def move_to(self, next_: LegacyWarehouseCreditClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy warehouse credit claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_exposure(self) -> float:
        return round(float(self.ends_at) * float(self.attempts), 2)

    def copy(self) -> LegacyWarehouseCreditClaim:
        return LegacyWarehouseCreditClaim(
            code=self.code,
            label=self.label,
            maximum=self.maximum,
            ends_at=self.ends_at,
            notes=self.notes,
            owner_id=self.owner_id,
            pinned=self.pinned,
            amount=self.amount,
            tags=self.tags,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_warehouse_credit_claim(code: str, label: str) -> LegacyWarehouseCreditClaim:
    """Starts a legacy warehouse credit claim in status idle."""
    return LegacyWarehouseCreditClaim(
        code=code,
        label=label,
        maximum=0.0,
        ends_at=0,
        notes="",
        owner_id="",
        pinned=False,
        amount=0.0,
        tags=[],
        attempts=0,
        status=LegacyWarehouseCreditClaimStatus.IDLE,
    )


class LegacyWarehouseCreditClaimRule(Protocol):
    """A rule a legacy warehouse credit claim must pass. Check returns its problems, or none."""

    def check(self, item: LegacyWarehouseCreditClaim) -> list[str]: ...


@dataclass
class LegacyWarehouseCreditClaimRequiredNotesRule:
    message: str

    def check(self, item: LegacyWarehouseCreditClaim) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyWarehouseCreditClaimMaximumRangeRule:
    min: float
    max: float

    def check(self, item: LegacyWarehouseCreditClaim) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class LegacyWarehouseCreditClaimEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: LegacyWarehouseCreditClaim) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class LegacyWarehouseCreditClaimAmountRangeRule:
    min: float
    max: float

    def check(self, item: LegacyWarehouseCreditClaim) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyWarehouseCreditClaimValidator:
    """Runs every rule of a legacy warehouse credit claim."""

    rules: list[LegacyWarehouseCreditClaimRule]

    def validate(self, item: LegacyWarehouseCreditClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyWarehouseCreditClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyWarehouseCreditClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_warehouse_credit_claim_validator() -> LegacyWarehouseCreditClaimValidator:
    return LegacyWarehouseCreditClaimValidator(
        rules=[LegacyWarehouseCreditClaimRequiredNotesRule(message="legacy warehouse credit claim needs this field"), LegacyWarehouseCreditClaimMaximumRangeRule(min=0.4, max=3036.7), LegacyWarehouseCreditClaimEndsAtRangeRule(min=32, max=3600), LegacyWarehouseCreditClaimAmountRangeRule(min=6.0, max=4943.1)],
    )


class LegacyWarehouseCreditClaimStore(Protocol):
    """Keeps legacy warehouse credit claims by code."""

    def find(self, code: str) -> LegacyWarehouseCreditClaim | None: ...

    def save(self, item: LegacyWarehouseCreditClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyWarehouseCreditClaim]: ...


@dataclass
class MemoryLegacyWarehouseCreditClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyWarehouseCreditClaim]
    order: list[str]

    def find(self, code: str) -> LegacyWarehouseCreditClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyWarehouseCreditClaim) -> None:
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

    def list(self) -> list[LegacyWarehouseCreditClaim]:
        out: list[LegacyWarehouseCreditClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_warehouse_credit_claim_store() -> LegacyWarehouseCreditClaimStore:
    return MemoryLegacyWarehouseCreditClaimStore(items={}, order=[])


@dataclass
class CachedLegacyWarehouseCreditClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyWarehouseCreditClaimStore
    entries: dict[str, LegacyWarehouseCreditClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyWarehouseCreditClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyWarehouseCreditClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyWarehouseCreditClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyWarehouseCreditClaim]:
        return self.inner.list()


def new_cached_legacy_warehouse_credit_claim_store(
    inner: MemoryLegacyWarehouseCreditClaimStore,
    ttl: int,
    clock: Clock,
) -> LegacyWarehouseCreditClaimStore:
    return CachedLegacyWarehouseCreditClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyWarehouseCreditClaimQuery:
    """Selects legacy warehouse credit claims. Empty fields match all."""

    label: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyWarehouseCreditClaim) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyWarehouseCreditClaim]) -> list[LegacyWarehouseCreditClaim]:
        matched: list[LegacyWarehouseCreditClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_warehouse_credit_claims(
    store: LegacyWarehouseCreditClaimStore,
    query: LegacyWarehouseCreditClaimQuery,
) -> list[LegacyWarehouseCreditClaim]:
    return query.apply(store.list())


@dataclass
class LegacyWarehouseCreditClaimView:
    """How screens and exports show a legacy warehouse credit claim."""

    code: str
    label: str
    maximum: str
    ends_at_text: str
    notes: str
    owner_id: str
    pinned_text: str
    amount: str
    attempts: str
    status_label: str


def to_legacy_warehouse_credit_claim_view(item: LegacyWarehouseCreditClaim) -> LegacyWarehouseCreditClaimView:
    return LegacyWarehouseCreditClaimView(
        code=item.code,
        label=item.label,
        maximum=format(item.maximum, ".2f"),
        ends_at_text=str(item.ends_at),
        notes=item.notes,
        owner_id=item.owner_id,
        pinned_text=f"{item.pinned}",
        amount=format(item.amount, ".2f"),
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_warehouse_credit_claim_views(
    items: list[LegacyWarehouseCreditClaim],
) -> list[LegacyWarehouseCreditClaimView]:
    views: list[LegacyWarehouseCreditClaimView] = []
    for item in items:
        views.append(to_legacy_warehouse_credit_claim_view(item))
    return views


def sum_legacy_warehouse_credit_claim_view(view: LegacyWarehouseCreditClaimView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_ends_at = int(view.ends_at_text)
    parsed_amount = float(view.amount)
    return parsed_maximum + float(parsed_ends_at) + parsed_amount


@dataclass
class LegacyWarehouseCreditClaimReport:
    """Totals of legacy warehouse credit claims by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_legacy_warehouse_credit_claim_report(
    title: str,
    items: list[LegacyWarehouseCreditClaim],
    clock: Clock,
) -> LegacyWarehouseCreditClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return LegacyWarehouseCreditClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_legacy_warehouse_credit_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_legacy_warehouse_credit_claim_code(code: str) -> str:
    """Puts a legacy warehouse credit claim code in its canonical LWCC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LWCC-"):
        return clean
    return f"LWCC-{clean.replace(' ', '-')}"


def legacy_warehouse_credit_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def legacy_warehouse_credit_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.24
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_warehouse_credit_manifests_for_claim(items: list[WarehouseCreditManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_legacy_warehouse_credit_claims_from_manifest(
    items: list[WarehouseCreditManifest],
) -> list[LegacyWarehouseCreditClaim]:
    out: list[LegacyWarehouseCreditClaim] = []
    for item in items:
        derived = new_legacy_warehouse_credit_claim(item.code + "-copy", item.label())
        out.append(derived)
    return out


def plan_legacy_warehouse_credit_claim(item: LegacyWarehouseCreditClaim) -> float:
    return warehouse_credit_target_weight(8, True)
