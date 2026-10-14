"""Fallback warehouse credit tiers: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class FallbackWarehouseCreditTierStatus(StrEnum):
    """Where a fallback warehouse credit tier is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FallbackWarehouseCreditTier:
    """One fallback warehouse credit tier, with what the planners need to act on it."""

    code: str
    label: str
    tags: list[str]
    channel: str
    region: str
    phone: str
    updated_at: int
    approved: bool
    quantity: int
    version: int
    status: FallbackWarehouseCreditTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackWarehouseCreditTierStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackWarehouseCreditTierStatus) -> bool:
        match self.status:
            case FallbackWarehouseCreditTierStatus.REQUESTED:
                return next_ == FallbackWarehouseCreditTierStatus.REVOKED
            case FallbackWarehouseCreditTierStatus.GRANTED:
                return next_ == FallbackWarehouseCreditTierStatus.REVOKED or next_ == FallbackWarehouseCreditTierStatus.EXPIRED
            case FallbackWarehouseCreditTierStatus.REVOKED:
                match next_:
                    case FallbackWarehouseCreditTierStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackWarehouseCreditTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback warehouse credit tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_value(self) -> float:
        return round(float(self.version) * float(self.quantity), 2)

    def copy(self) -> FallbackWarehouseCreditTier:
        return FallbackWarehouseCreditTier(
            code=self.code,
            label=self.label,
            tags=self.tags,
            channel=self.channel,
            region=self.region,
            phone=self.phone,
            updated_at=self.updated_at,
            approved=self.approved,
            quantity=self.quantity,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_fallback_warehouse_credit_tier(code: str, label: str) -> FallbackWarehouseCreditTier:
    """Starts a fallback warehouse credit tier in status requested."""
    return FallbackWarehouseCreditTier(
        code=code,
        label=label,
        tags=[],
        channel="",
        region="",
        phone="",
        updated_at=0,
        approved=False,
        quantity=0,
        version=0,
        status=FallbackWarehouseCreditTierStatus.REQUESTED,
    )


class FallbackWarehouseCreditTierRule(Protocol):
    """A rule a fallback warehouse credit tier must pass. Check returns its problems, or none."""

    def check(self, item: FallbackWarehouseCreditTier) -> list[str]: ...


@dataclass
class FallbackWarehouseCreditTierAllowedPhoneRule:
    allowed: list[str]

    def check(self, item: FallbackWarehouseCreditTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.phone) in self.allowed:
            return [f"phone {item.phone} is stale"]
        return []


@dataclass
class FallbackWarehouseCreditTierChannelLengthRule:
    max_length: int

    def check(self, item: FallbackWarehouseCreditTier) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackWarehouseCreditTierCodeLengthRule:
    max_length: int

    def check(self, item: FallbackWarehouseCreditTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackWarehouseCreditTierValidator:
    """Runs every rule of a fallback warehouse credit tier."""

    rules: list[FallbackWarehouseCreditTierRule]

    def validate(self, item: FallbackWarehouseCreditTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackWarehouseCreditTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackWarehouseCreditTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_warehouse_credit_tier_validator() -> FallbackWarehouseCreditTierValidator:
    return FallbackWarehouseCreditTierValidator(
        rules=[FallbackWarehouseCreditTierAllowedPhoneRule(allowed=["default"]), FallbackWarehouseCreditTierChannelLengthRule(max_length=86400), FallbackWarehouseCreditTierCodeLengthRule(max_length=1000)],
    )


class FallbackWarehouseCreditTierStore(Protocol):
    """Keeps fallback warehouse credit tiers by code."""

    def find(self, code: str) -> FallbackWarehouseCreditTier | None: ...

    def save(self, item: FallbackWarehouseCreditTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackWarehouseCreditTier]: ...


@dataclass
class MemoryFallbackWarehouseCreditTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackWarehouseCreditTier]
    order: list[str]

    def find(self, code: str) -> FallbackWarehouseCreditTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackWarehouseCreditTier) -> None:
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

    def list(self) -> list[FallbackWarehouseCreditTier]:
        out: list[FallbackWarehouseCreditTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_warehouse_credit_tier_store() -> FallbackWarehouseCreditTierStore:
    return MemoryFallbackWarehouseCreditTierStore(items={}, order=[])


@dataclass
class CachedFallbackWarehouseCreditTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackWarehouseCreditTierStore
    entries: dict[str, FallbackWarehouseCreditTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackWarehouseCreditTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackWarehouseCreditTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackWarehouseCreditTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackWarehouseCreditTier]:
        return self.inner.list()


def new_cached_fallback_warehouse_credit_tier_store(
    inner: MemoryFallbackWarehouseCreditTierStore,
    ttl: int,
    clock: Clock,
) -> FallbackWarehouseCreditTierStore:
    return CachedFallbackWarehouseCreditTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackWarehouseCreditTierQuery:
    """Selects fallback warehouse credit tiers. Empty fields match all."""

    channel: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackWarehouseCreditTier) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackWarehouseCreditTier]) -> list[FallbackWarehouseCreditTier]:
        matched: list[FallbackWarehouseCreditTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_warehouse_credit_tiers(
    store: FallbackWarehouseCreditTierStore,
    query: FallbackWarehouseCreditTierQuery,
) -> list[FallbackWarehouseCreditTier]:
    return query.apply(store.list())


@dataclass
class FallbackWarehouseCreditTierView:
    """How screens and exports show a fallback warehouse credit tier."""

    code: str
    label: str
    channel: str
    region: str
    phone: str
    updated_at: str
    approved: str
    quantity: str
    version: str
    status_label: str


def to_fallback_warehouse_credit_tier_view(item: FallbackWarehouseCreditTier) -> FallbackWarehouseCreditTierView:
    return FallbackWarehouseCreditTierView(
        code=item.code,
        label=item.label,
        channel=item.channel,
        region=truncate(item.region, 64),
        phone=item.phone,
        updated_at=str(item.updated_at),
        approved=f"{item.approved}",
        quantity=str(item.quantity),
        version=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_warehouse_credit_tier_views(
    items: list[FallbackWarehouseCreditTier],
) -> list[FallbackWarehouseCreditTierView]:
    views: list[FallbackWarehouseCreditTierView] = []
    for item in items:
        views.append(to_fallback_warehouse_credit_tier_view(item))
    return views


def sum_fallback_warehouse_credit_tier_view(view: FallbackWarehouseCreditTierView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_quantity = int(view.quantity)
    parsed_version = int(view.version)
    return float(parsed_updated_at) + float(parsed_quantity) + float(parsed_version)


@dataclass
class FallbackWarehouseCreditTierDesk:
    """Moves fallback warehouse credit tiers through their life cycle and keeps a journal of what it did."""

    store: FallbackWarehouseCreditTierStore
    validator: FallbackWarehouseCreditTierValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback warehouse credit tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackWarehouseCreditTierStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback warehouse credit tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackWarehouseCreditTierStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_fallback_warehouse_credit_tier_desk(
    store: FallbackWarehouseCreditTierStore,
    clock: Clock,
) -> FallbackWarehouseCreditTierDesk:
    return FallbackWarehouseCreditTierDesk(
        store=store,
        validator=default_fallback_warehouse_credit_tier_validator(),
        clock=clock,
        journal=[],
    )


def classify_fallback_warehouse_credit_tier(score: float) -> str:
    """Names the band a fallback warehouse credit tier score falls in."""
    if score < 65.9:
        return "medium"
    if score < 85.5:
        return "minimal"
    return "ok"


def fallback_warehouse_credit_tier_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
