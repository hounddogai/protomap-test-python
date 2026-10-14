"""Primary warehouse credit claims: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryWarehouseCreditClaimStatus(StrEnum):
    """Where a primary warehouse credit claim is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryWarehouseCreditClaim:
    """A primary warehouse credit claim as the warehouse credit team keeps it."""

    code: str
    title: str
    summary: str
    discount: float
    name: str
    category: str
    cost: float
    revision: int
    schema_version: int
    updated_at: int
    watermark: int
    status: PrimaryWarehouseCreditClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryWarehouseCreditClaimStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryWarehouseCreditClaimStatus) -> bool:
        match self.status:
            case PrimaryWarehouseCreditClaimStatus.OPEN:
                return next_ == PrimaryWarehouseCreditClaimStatus.IN_REVIEW or next_ == PrimaryWarehouseCreditClaimStatus.RESOLVED
            case PrimaryWarehouseCreditClaimStatus.IN_REVIEW:
                match next_:
                    case PrimaryWarehouseCreditClaimStatus.RESOLVED | PrimaryWarehouseCreditClaimStatus.REOPENED:
                        return True
                return False
            case PrimaryWarehouseCreditClaimStatus.RESOLVED:
                return next_ == PrimaryWarehouseCreditClaimStatus.REOPENED or next_ == PrimaryWarehouseCreditClaimStatus.ARCHIVED
            case PrimaryWarehouseCreditClaimStatus.REOPENED:
                return next_ == PrimaryWarehouseCreditClaimStatus.ARCHIVED
        return False

    def move_to(self, next_: PrimaryWarehouseCreditClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary warehouse credit claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{'primary warehouse credit claim'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.revision) + float(self.updated_at), 2)

    def copy(self) -> PrimaryWarehouseCreditClaim:
        return PrimaryWarehouseCreditClaim(
            code=self.code,
            title=self.title,
            summary=self.summary,
            discount=self.discount,
            name=self.name,
            category=self.category,
            cost=self.cost,
            revision=self.revision,
            schema_version=self.schema_version,
            updated_at=self.updated_at,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_primary_warehouse_credit_claim(code: str, title: str) -> PrimaryWarehouseCreditClaim:
    """Starts a primary warehouse credit claim in status open."""
    return PrimaryWarehouseCreditClaim(
        code=code,
        title=title,
        summary="",
        discount=0.0,
        name="",
        category="",
        cost=0.0,
        revision=0,
        schema_version=0,
        updated_at=0,
        watermark=0,
        status=PrimaryWarehouseCreditClaimStatus.OPEN,
    )


class PrimaryWarehouseCreditClaimRule(Protocol):
    """A rule a primary warehouse credit claim must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryWarehouseCreditClaim) -> list[str]: ...


@dataclass
class PrimaryWarehouseCreditClaimCostRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryWarehouseCreditClaim) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryWarehouseCreditClaimAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PrimaryWarehouseCreditClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class PrimaryWarehouseCreditClaimRequiredCodeRule:
    message: str

    def check(self, item: PrimaryWarehouseCreditClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryWarehouseCreditClaimValidator:
    """Runs every rule of a primary warehouse credit claim."""

    rules: list[PrimaryWarehouseCreditClaimRule]

    def validate(self, item: PrimaryWarehouseCreditClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryWarehouseCreditClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryWarehouseCreditClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_warehouse_credit_claim_validator() -> PrimaryWarehouseCreditClaimValidator:
    return PrimaryWarehouseCreditClaimValidator(
        rules=[PrimaryWarehouseCreditClaimCostRangeRule(min=2.2, max=1902.0), PrimaryWarehouseCreditClaimAllowedCodeRule(allowed=["default"]), PrimaryWarehouseCreditClaimRequiredCodeRule(message="primary warehouse credit claim needs an entry")],
    )


class PrimaryWarehouseCreditClaimStore(Protocol):
    """Keeps primary warehouse credit claims by code."""

    def find(self, code: str) -> PrimaryWarehouseCreditClaim | None: ...

    def save(self, item: PrimaryWarehouseCreditClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryWarehouseCreditClaim]: ...


@dataclass
class MemoryPrimaryWarehouseCreditClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryWarehouseCreditClaim]
    order: list[str]

    def find(self, code: str) -> PrimaryWarehouseCreditClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryWarehouseCreditClaim) -> None:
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

    def list(self) -> list[PrimaryWarehouseCreditClaim]:
        out: list[PrimaryWarehouseCreditClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_warehouse_credit_claim_store() -> PrimaryWarehouseCreditClaimStore:
    return MemoryPrimaryWarehouseCreditClaimStore(items={}, order=[])


@dataclass
class CachedPrimaryWarehouseCreditClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryWarehouseCreditClaimStore
    entries: dict[str, PrimaryWarehouseCreditClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryWarehouseCreditClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryWarehouseCreditClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryWarehouseCreditClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryWarehouseCreditClaim]:
        return self.inner.list()


def new_cached_primary_warehouse_credit_claim_store(
    inner: MemoryPrimaryWarehouseCreditClaimStore,
    ttl: int,
    clock: Clock,
) -> PrimaryWarehouseCreditClaimStore:
    return CachedPrimaryWarehouseCreditClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryWarehouseCreditClaimQuery:
    """Selects primary warehouse credit claims. Empty fields match all."""

    category: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryWarehouseCreditClaim) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryWarehouseCreditClaim]) -> list[PrimaryWarehouseCreditClaim]:
        matched: list[PrimaryWarehouseCreditClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_warehouse_credit_claims(
    store: PrimaryWarehouseCreditClaimStore,
    query: PrimaryWarehouseCreditClaimQuery,
) -> list[PrimaryWarehouseCreditClaim]:
    return query.apply(store.list())


@dataclass
class PrimaryWarehouseCreditClaimReport:
    """Totals of primary warehouse credit claims by category."""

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


def build_primary_warehouse_credit_claim_report(
    title: str,
    items: list[PrimaryWarehouseCreditClaim],
    clock: Clock,
) -> PrimaryWarehouseCreditClaimReport:
    groups: dict[str, list[PrimaryWarehouseCreditClaim]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryWarehouseCreditClaim] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return PrimaryWarehouseCreditClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryWarehouseCreditClaimService:
    """Moves primary warehouse credit claims through their life cycle and keeps a journal of what it did."""

    store: PrimaryWarehouseCreditClaimStore
    validator: PrimaryWarehouseCreditClaimValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary warehouse credit claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryWarehouseCreditClaimStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary warehouse credit claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryWarehouseCreditClaimStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_primary_warehouse_credit_claim_service(
    store: PrimaryWarehouseCreditClaimStore,
    clock: Clock,
) -> PrimaryWarehouseCreditClaimService:
    return PrimaryWarehouseCreditClaimService(
        store=store,
        validator=default_primary_warehouse_credit_claim_validator(),
        clock=clock,
        journal=[],
    )


def primary_warehouse_credit_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_primary_warehouse_credit_claim_code(code: str) -> str:
    """Puts a primary warehouse credit claim code in its canonical PWCC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PWCC-"):
        return clean
    return f"PWCC-{clean.replace(' ', '-')}"


def probe_primary_warehouse_credit_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-warehouse-credit-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
