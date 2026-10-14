"""Fallback variant thresholds: the record, its stores, views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.override_item.scheduled_guardrail_estimate import (
    ScheduledGuardrailEstimate,
    scheduled_guardrail_estimate_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class FallbackVariantThresholdStatus(StrEnum):
    """Where a fallback variant threshold is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FallbackVariantThreshold:
    """A fallback variant threshold as the variant team keeps it."""

    code: str
    title: str
    feature_name: str
    priority: int
    rate: float
    maximum: float
    window_days: int
    budget: float
    category: str
    status: FallbackVariantThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackVariantThresholdStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FallbackVariantThresholdStatus) -> bool:
        match self.status:
            case FallbackVariantThresholdStatus.DRAFT:
                return next_ == FallbackVariantThresholdStatus.ACTIVE or next_ == FallbackVariantThresholdStatus.SUSPENDED
            case FallbackVariantThresholdStatus.PENDING:
                match next_:
                    case FallbackVariantThresholdStatus.ACTIVE | FallbackVariantThresholdStatus.SUSPENDED:
                        return True
                return False
            case FallbackVariantThresholdStatus.ACTIVE:
                return next_ == FallbackVariantThresholdStatus.SUSPENDED
            case FallbackVariantThresholdStatus.SUSPENDED:
                match next_:
                    case FallbackVariantThresholdStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackVariantThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback variant threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_load(self) -> float:
        return round(self.rate + self.budget, 2)

    def copy(self) -> FallbackVariantThreshold:
        return FallbackVariantThreshold(
            code=self.code,
            title=self.title,
            feature_name=self.feature_name,
            priority=self.priority,
            rate=self.rate,
            maximum=self.maximum,
            window_days=self.window_days,
            budget=self.budget,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_fallback_variant_threshold(code: str, title: str) -> FallbackVariantThreshold:
    """Starts a fallback variant threshold in status draft."""
    return FallbackVariantThreshold(
        code=code,
        title=title,
        feature_name="",
        priority=0,
        rate=0.0,
        maximum=0.0,
        window_days=0,
        budget=0.0,
        category="",
        status=FallbackVariantThresholdStatus.DRAFT,
    )


class FallbackVariantThresholdStore(Protocol):
    """Keeps fallback variant thresholds by code."""

    def find(self, code: str) -> FallbackVariantThreshold | None: ...

    def save(self, item: FallbackVariantThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackVariantThreshold]: ...


@dataclass
class MemoryFallbackVariantThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackVariantThreshold]
    order: list[str]

    def find(self, code: str) -> FallbackVariantThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackVariantThreshold) -> None:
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

    def list(self) -> list[FallbackVariantThreshold]:
        out: list[FallbackVariantThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_variant_threshold_store() -> FallbackVariantThresholdStore:
    return MemoryFallbackVariantThresholdStore(items={}, order=[])


@dataclass
class CachedFallbackVariantThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackVariantThresholdStore
    entries: dict[str, FallbackVariantThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackVariantThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackVariantThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackVariantThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackVariantThreshold]:
        return self.inner.list()


def new_cached_fallback_variant_threshold_store(
    inner: MemoryFallbackVariantThresholdStore,
    ttl: int,
    clock: Clock,
) -> FallbackVariantThresholdStore:
    return CachedFallbackVariantThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackVariantThresholdQuery:
    """Selects fallback variant thresholds. Empty fields match all."""

    category: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackVariantThreshold) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackVariantThreshold]) -> list[FallbackVariantThreshold]:
        matched: list[FallbackVariantThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_variant_thresholds(
    store: FallbackVariantThresholdStore,
    query: FallbackVariantThresholdQuery,
) -> list[FallbackVariantThreshold]:
    return query.apply(store.list())


@dataclass
class FallbackVariantThresholdView:
    """How screens and exports show a fallback variant threshold."""

    code: str
    title_text: str
    feature_name: str
    priority: str
    rate_text: str
    maximum: str
    window_days: str
    budget: str
    category: str
    status_label: str


def to_fallback_variant_threshold_view(item: FallbackVariantThreshold) -> FallbackVariantThresholdView:
    return FallbackVariantThresholdView(
        code=item.code,
        title_text=item.title,
        feature_name=truncate(item.feature_name, 40),
        priority=str(item.priority),
        rate_text=format(item.rate, ".2f"),
        maximum=format(item.maximum, ".2f"),
        window_days=str(item.window_days),
        budget=format(item.budget, ".2f"),
        category=truncate(item.category, 80),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_variant_threshold_views(
    items: list[FallbackVariantThreshold],
) -> list[FallbackVariantThresholdView]:
    views: list[FallbackVariantThresholdView] = []
    for item in items:
        views.append(to_fallback_variant_threshold_view(item))
    return views


def sum_fallback_variant_threshold_view(view: FallbackVariantThresholdView) -> float:
    parsed_priority = int(view.priority)
    parsed_rate = float(view.rate_text)
    parsed_maximum = float(view.maximum)
    return float(parsed_priority) + parsed_rate + parsed_maximum


def probe_fallback_variant_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-variant-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def fallback_variant_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.63
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def fallback_variant_threshold_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_fallback_variant_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_scheduled_guardrail_estimates_for_threshold(
    items: list[ScheduledGuardrailEstimate],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_fallback_variant_thresholds_from_estimate(
    items: list[ScheduledGuardrailEstimate],
) -> list[FallbackVariantThreshold]:
    out: list[FallbackVariantThreshold] = []
    for item in items:
        derived = new_fallback_variant_threshold(item.code + "-next", item.label())
        out.append(derived)
    return out


def normalize_fallback_variant_threshold(item: FallbackVariantThreshold) -> float:
    return scheduled_guardrail_estimate_weight(1, True)
