"""Weighted variant claims: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class WeightedVariantClaimStatus(StrEnum):
    """Where a weighted variant claim is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class WeightedVariantClaim:
    """A weighted variant claim. Its code is unique within a tenant."""

    code: str
    title: str
    owner_id: str
    active: bool
    sequence: int
    margin: float
    status: WeightedVariantClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedVariantClaimStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: WeightedVariantClaimStatus) -> bool:
        match self.status:
            case WeightedVariantClaimStatus.PROPOSED:
                return next_ == WeightedVariantClaimStatus.APPROVED or next_ == WeightedVariantClaimStatus.WITHDRAWN
            case WeightedVariantClaimStatus.APPROVED:
                match next_:
                    case WeightedVariantClaimStatus.REJECTED:
                        return True
                return False
            case WeightedVariantClaimStatus.REJECTED:
                return next_ == WeightedVariantClaimStatus.WITHDRAWN
        return False

    def move_to(self, next_: WeightedVariantClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted variant claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'weighted variant claim'} {self.code}"

    def net_exposure(self) -> float:
        return round(self.margin * float(self.sequence), 2)

    def copy(self) -> WeightedVariantClaim:
        return WeightedVariantClaim(
            code=self.code,
            title=self.title,
            owner_id=self.owner_id,
            active=self.active,
            sequence=self.sequence,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_variant_claim(code: str, title: str) -> WeightedVariantClaim:
    """Starts a weighted variant claim in status proposed."""
    return WeightedVariantClaim(
        code=code,
        title=title,
        owner_id="",
        active=False,
        sequence=0,
        margin=0.0,
        status=WeightedVariantClaimStatus.PROPOSED,
    )


class WeightedVariantClaimRule(Protocol):
    """A rule a weighted variant claim must pass. Check returns its problems, or none."""

    def check(self, item: WeightedVariantClaim) -> list[str]: ...


@dataclass
class WeightedVariantClaimTitleLengthRule:
    max_length: int

    def check(self, item: WeightedVariantClaim) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedVariantClaimOwnerIdLengthRule:
    max_length: int

    def check(self, item: WeightedVariantClaim) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedVariantClaimCodePrefixRule:
    prefix: str

    def check(self, item: WeightedVariantClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedVariantClaimValidator:
    """Runs every rule of a weighted variant claim."""

    rules: list[WeightedVariantClaimRule]

    def validate(self, item: WeightedVariantClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedVariantClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedVariantClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_variant_claim_validator() -> WeightedVariantClaimValidator:
    return WeightedVariantClaimValidator(
        rules=[WeightedVariantClaimTitleLengthRule(max_length=120), WeightedVariantClaimOwnerIdLengthRule(max_length=32), WeightedVariantClaimCodePrefixRule(prefix="OPS")],
    )


class WeightedVariantClaimStore(Protocol):
    """Keeps weighted variant claims by code."""

    def find(self, code: str) -> WeightedVariantClaim | None: ...

    def save(self, item: WeightedVariantClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedVariantClaim]: ...


@dataclass
class MemoryWeightedVariantClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedVariantClaim]
    order: list[str]

    def find(self, code: str) -> WeightedVariantClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedVariantClaim) -> None:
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

    def list(self) -> list[WeightedVariantClaim]:
        out: list[WeightedVariantClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_variant_claim_store() -> WeightedVariantClaimStore:
    return MemoryWeightedVariantClaimStore(items={}, order=[])


@dataclass
class CachedWeightedVariantClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedVariantClaimStore
    entries: dict[str, WeightedVariantClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedVariantClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedVariantClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedVariantClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedVariantClaim]:
        return self.inner.list()


def new_cached_weighted_variant_claim_store(
    inner: MemoryWeightedVariantClaimStore,
    ttl: int,
    clock: Clock,
) -> WeightedVariantClaimStore:
    return CachedWeightedVariantClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedVariantClaimQuery:
    """Selects weighted variant claims. Empty fields match all."""

    title: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedVariantClaim) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedVariantClaim]) -> list[WeightedVariantClaim]:
        matched: list[WeightedVariantClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_variant_claims(
    store: WeightedVariantClaimStore,
    query: WeightedVariantClaimQuery,
) -> list[WeightedVariantClaim]:
    return query.apply(store.list())


@dataclass
class WeightedVariantClaimView:
    """How screens and exports show a weighted variant claim."""

    code: str
    title: str
    owner_id: str
    active: str
    sequence: str
    margin: str
    status_label: str


def to_weighted_variant_claim_view(item: WeightedVariantClaim) -> WeightedVariantClaimView:
    return WeightedVariantClaimView(
        code=item.code,
        title=item.title,
        owner_id=item.owner_id,
        active=f"{item.active}",
        sequence=str(item.sequence),
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_variant_claim_views(items: list[WeightedVariantClaim]) -> list[WeightedVariantClaimView]:
    views: list[WeightedVariantClaimView] = []
    for item in items:
        views.append(to_weighted_variant_claim_view(item))
    return views


def sum_weighted_variant_claim_view(view: WeightedVariantClaimView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_margin = float(view.margin)
    return float(parsed_sequence) + parsed_margin


def weighted_variant_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 57102.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 57102.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_weighted_variant_claim(score: float) -> str:
    """Names the band a weighted variant claim score falls in."""
    if score < 42.8:
        return "critical"
    if score < 46.5:
        return "watch"
    if score < 86.9:
        return "ok"
    if score < 98.1:
        return "low"
    return "minimal"


def weighted_variant_claim_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
