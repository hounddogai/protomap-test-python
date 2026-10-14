"""Variant tiers: the record, its validation rules, stores, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.notice.metric_notice import MetricNotice, classify_metric_notice
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class VariantTierStatus(StrEnum):
    """Where a variant tier is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class VariantTier:
    """A variant tier. Its code is unique within a tenant."""

    code: str
    label: str
    country: str
    threshold: float
    region: str
    weight: float
    status: VariantTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantTierStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: VariantTierStatus) -> bool:
        match self.status:
            case VariantTierStatus.DRAFT:
                match next_:
                    case VariantTierStatus.PENDING:
                        return True
                return False
            case VariantTierStatus.PENDING:
                return next_ == VariantTierStatus.ACTIVE
            case VariantTierStatus.ACTIVE:
                return next_ == VariantTierStatus.SUSPENDED
            case VariantTierStatus.SUSPENDED:
                match next_:
                    case VariantTierStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: VariantTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_value(self) -> float:
        return round(self.weight - self.threshold, 2)

    def copy(self) -> VariantTier:
        return VariantTier(
            code=self.code,
            label=self.label,
            country=self.country,
            threshold=self.threshold,
            region=self.region,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_variant_tier(code: str, label: str) -> VariantTier:
    """Starts a variant tier in status draft."""
    return VariantTier(
        code=code,
        label=label,
        country="",
        threshold=0.0,
        region="",
        weight=0.0,
        status=VariantTierStatus.DRAFT,
    )


class VariantTierRule(Protocol):
    """A rule a variant tier must pass. Check returns its problems, or none."""

    def check(self, item: VariantTier) -> list[str]: ...


@dataclass
class VariantTierCodePrefixRule:
    prefix: str

    def check(self, item: VariantTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class VariantTierRequiredCountryRule:
    message: str

    def check(self, item: VariantTier) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantTierRegionLengthRule:
    max_length: int

    def check(self, item: VariantTier) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class VariantTierCountryLengthRule:
    max_length: int

    def check(self, item: VariantTier) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class VariantTierAllowedRegionRule:
    allowed: list[str]

    def check(self, item: VariantTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is too long"]
        return []


@dataclass
class VariantTierValidator:
    """Runs every rule of a variant tier."""

    rules: list[VariantTierRule]

    def validate(self, item: VariantTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: VariantTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[VariantTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_variant_tier_validator() -> VariantTierValidator:
    return VariantTierValidator(
        rules=[VariantTierCodePrefixRule(prefix="OPS"), VariantTierRequiredCountryRule(message="variant tier needs a value"), VariantTierRegionLengthRule(max_length=120), VariantTierCountryLengthRule(max_length=86400), VariantTierAllowedRegionRule(allowed=["seasonal", "legacy"])],
    )


class VariantTierStore(Protocol):
    """Keeps variant tiers by code."""

    def find(self, code: str) -> VariantTier | None: ...

    def save(self, item: VariantTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[VariantTier]: ...


@dataclass
class MemoryVariantTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, VariantTier]
    order: list[str]

    def find(self, code: str) -> VariantTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: VariantTier) -> None:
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

    def list(self) -> list[VariantTier]:
        out: list[VariantTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_variant_tier_store() -> VariantTierStore:
    return MemoryVariantTierStore(items={}, order=[])


@dataclass
class CachedVariantTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryVariantTierStore
    entries: dict[str, VariantTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> VariantTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> VariantTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: VariantTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[VariantTier]:
        return self.inner.list()


def new_cached_variant_tier_store(inner: MemoryVariantTierStore, ttl: int, clock: Clock) -> VariantTierStore:
    return CachedVariantTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class VariantTierQuery:
    """Selects variant tiers. Empty fields match all."""

    country: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: VariantTier) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[VariantTier]) -> list[VariantTier]:
        matched: list[VariantTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_variant_tiers(store: VariantTierStore, query: VariantTierQuery) -> list[VariantTier]:
    return query.apply(store.list())


def variant_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 7513.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 7513.0:
            break
        spent += amount
        accepted += 1
    return accepted


def variant_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.17
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_metric_notices_for_tier(items: list[MetricNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_variant_tiers_from_notice(items: list[MetricNotice]) -> list[VariantTier]:
    out: list[VariantTier] = []
    for item in items:
        derived = new_variant_tier(item.code + "-draft", item.label())
        out.append(derived)
    return out


def split_variant_tier(item: VariantTier) -> str:
    return classify_metric_notice(item.projected_value())
