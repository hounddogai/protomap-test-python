"""Scheduled query plan tiers: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.entry_policy.capped_cache_entry_reservation import (
    CappedCacheEntryReservation,
)
from acme_data.domains.semantic.cache_entry.entry_policy.strict_cache_entry_proposal import (
    strict_cache_entry_proposal_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ScheduledQueryPlanTierStatus(StrEnum):
    """Where a scheduled query plan tier is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledQueryPlanTier:
    """One scheduled query plan tier, with what the planners need to act on it."""

    code: str
    label: str
    channel: str
    attributes: dict[str, str]
    sample_rate: float
    currency: str
    status: ScheduledQueryPlanTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledQueryPlanTierStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledQueryPlanTierStatus) -> bool:
        match self.status:
            case ScheduledQueryPlanTierStatus.DRAFT:
                return next_ == ScheduledQueryPlanTierStatus.SUSPENDED or next_ == ScheduledQueryPlanTierStatus.CLOSED
            case ScheduledQueryPlanTierStatus.PENDING:
                return next_ == ScheduledQueryPlanTierStatus.CLOSED
            case ScheduledQueryPlanTierStatus.ACTIVE:
                return next_ == ScheduledQueryPlanTierStatus.SUSPENDED or next_ == ScheduledQueryPlanTierStatus.CLOSED
            case ScheduledQueryPlanTierStatus.SUSPENDED:
                match next_:
                    case ScheduledQueryPlanTierStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledQueryPlanTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled query plan tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return self.sample_rate

    def copy(self) -> ScheduledQueryPlanTier:
        return ScheduledQueryPlanTier(
            code=self.code,
            label=self.label,
            channel=self.channel,
            attributes=self.attributes,
            sample_rate=self.sample_rate,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_scheduled_query_plan_tier(code: str, label: str) -> ScheduledQueryPlanTier:
    """Starts a scheduled query plan tier in status draft."""
    return ScheduledQueryPlanTier(
        code=code,
        label=label,
        channel="",
        attributes={},
        sample_rate=0.0,
        currency="",
        status=ScheduledQueryPlanTierStatus.DRAFT,
    )


class ScheduledQueryPlanTierRule(Protocol):
    """A rule a scheduled query plan tier must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledQueryPlanTier) -> list[str]: ...


@dataclass
class ScheduledQueryPlanTierCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledQueryPlanTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledQueryPlanTierCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledQueryPlanTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledQueryPlanTierLabelLengthRule:
    max_length: int

    def check(self, item: ScheduledQueryPlanTier) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledQueryPlanTierAllowedCurrencyRule:
    allowed: list[str]

    def check(self, item: ScheduledQueryPlanTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.currency) in self.allowed:
            return [f"currency {item.currency} is duplicated"]
        return []


@dataclass
class ScheduledQueryPlanTierValidator:
    """Runs every rule of a scheduled query plan tier."""

    rules: list[ScheduledQueryPlanTierRule]

    def validate(self, item: ScheduledQueryPlanTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledQueryPlanTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledQueryPlanTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_query_plan_tier_validator() -> ScheduledQueryPlanTierValidator:
    return ScheduledQueryPlanTierValidator(
        rules=[ScheduledQueryPlanTierCodeLengthRule(max_length=1000), ScheduledQueryPlanTierCodePrefixRule(prefix="X"), ScheduledQueryPlanTierLabelLengthRule(max_length=80), ScheduledQueryPlanTierAllowedCurrencyRule(allowed=["global", "rolling"])],
    )


class ScheduledQueryPlanTierStore(Protocol):
    """Keeps scheduled query plan tiers by code."""

    def find(self, code: str) -> ScheduledQueryPlanTier | None: ...

    def save(self, item: ScheduledQueryPlanTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledQueryPlanTier]: ...


@dataclass
class MemoryScheduledQueryPlanTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledQueryPlanTier]
    order: list[str]

    def find(self, code: str) -> ScheduledQueryPlanTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledQueryPlanTier) -> None:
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

    def list(self) -> list[ScheduledQueryPlanTier]:
        out: list[ScheduledQueryPlanTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_query_plan_tier_store() -> ScheduledQueryPlanTierStore:
    return MemoryScheduledQueryPlanTierStore(items={}, order=[])


@dataclass
class CachedScheduledQueryPlanTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledQueryPlanTierStore
    entries: dict[str, ScheduledQueryPlanTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledQueryPlanTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledQueryPlanTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledQueryPlanTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledQueryPlanTier]:
        return self.inner.list()


def new_cached_scheduled_query_plan_tier_store(
    inner: MemoryScheduledQueryPlanTierStore,
    ttl: int,
    clock: Clock,
) -> ScheduledQueryPlanTierStore:
    return CachedScheduledQueryPlanTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledQueryPlanTierQuery:
    """Selects scheduled query plan tiers. Empty fields match all."""

    channel: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledQueryPlanTier) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledQueryPlanTier]) -> list[ScheduledQueryPlanTier]:
        matched: list[ScheduledQueryPlanTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_query_plan_tiers(
    store: ScheduledQueryPlanTierStore,
    query: ScheduledQueryPlanTierQuery,
) -> list[ScheduledQueryPlanTier]:
    return query.apply(store.list())


@dataclass
class ScheduledQueryPlanTierService:
    """Moves scheduled query plan tiers through their life cycle and keeps a journal of what it did."""

    store: ScheduledQueryPlanTierStore
    validator: ScheduledQueryPlanTierValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled query plan tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledQueryPlanTierStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled query plan tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledQueryPlanTierStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_scheduled_query_plan_tier_service(
    store: ScheduledQueryPlanTierStore,
    clock: Clock,
) -> ScheduledQueryPlanTierService:
    return ScheduledQueryPlanTierService(
        store=store,
        validator=default_scheduled_query_plan_tier_validator(),
        clock=clock,
        journal=[],
    )


def normalize_scheduled_query_plan_tier_code(code: str) -> str:
    """Puts a scheduled query plan tier code in its canonical SQPT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SQPT-"):
        return clean
    return f"SQPT-{clean.replace(' ', '-')}"


def scheduled_query_plan_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 29680.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 29680.0:
            break
        spent += amount
        accepted += 1
    return accepted


def scheduled_query_plan_tier_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_capped_cache_entry_reservations_for_tier(
    items: list[CappedCacheEntryReservation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_scheduled_query_plan_tiers_from_reservation(
    items: list[CappedCacheEntryReservation],
) -> list[ScheduledQueryPlanTier]:
    out: list[ScheduledQueryPlanTier] = []
    for item in items:
        derived = new_scheduled_query_plan_tier(item.code + "-copy", item.label())
        out.append(derived)
    return out


def project_scheduled_query_plan_tier(item: ScheduledQueryPlanTier) -> float:
    return strict_cache_entry_proposal_weight(5, True)
