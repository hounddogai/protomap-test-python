"""Fallback dead letter tiers: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.threshold.default_schema_threshold import (
    normalize_default_schema_threshold_code,
)
from acme_data.domains.streaming.schema.threshold.primary_schema_quota import PrimarySchemaQuota
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize, truncate


class FallbackDeadLetterTierStatus(StrEnum):
    """Where a fallback dead letter tier is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FallbackDeadLetterTier:
    """The record of a fallback dead letter tier and its current status."""

    code: str
    label: str
    visible: bool
    partition: str
    approved: bool
    locale: str
    active: bool
    score: float
    ends_at: int
    reviewer: str
    status: FallbackDeadLetterTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackDeadLetterTierStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FallbackDeadLetterTierStatus) -> bool:
        match self.status:
            case FallbackDeadLetterTierStatus.OPEN:
                return next_ == FallbackDeadLetterTierStatus.RESOLVED
            case FallbackDeadLetterTierStatus.IN_REVIEW:
                return next_ == FallbackDeadLetterTierStatus.ARCHIVED
            case FallbackDeadLetterTierStatus.RESOLVED:
                match next_:
                    case FallbackDeadLetterTierStatus.REOPENED | FallbackDeadLetterTierStatus.ARCHIVED:
                        return True
                return False
            case FallbackDeadLetterTierStatus.REOPENED:
                return next_ == FallbackDeadLetterTierStatus.ARCHIVED
        return False

    def move_to(self, next_: FallbackDeadLetterTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback dead letter tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_value(self) -> float:
        return round(self.score + float(self.ends_at), 2)

    def copy(self) -> FallbackDeadLetterTier:
        return FallbackDeadLetterTier(
            code=self.code,
            label=self.label,
            visible=self.visible,
            partition=self.partition,
            approved=self.approved,
            locale=self.locale,
            active=self.active,
            score=self.score,
            ends_at=self.ends_at,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_fallback_dead_letter_tier(code: str, label: str) -> FallbackDeadLetterTier:
    """Starts a fallback dead letter tier in status open."""
    return FallbackDeadLetterTier(
        code=code,
        label=label,
        visible=False,
        partition="",
        approved=False,
        locale="",
        active=False,
        score=0.0,
        ends_at=0,
        reviewer="",
        status=FallbackDeadLetterTierStatus.OPEN,
    )


class FallbackDeadLetterTierRule(Protocol):
    """A rule a fallback dead letter tier must pass. Check returns its problems, or none."""

    def check(self, item: FallbackDeadLetterTier) -> list[str]: ...


@dataclass
class FallbackDeadLetterTierRequiredPartitionRule:
    message: str

    def check(self, item: FallbackDeadLetterTier) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackDeadLetterTierVisibleGuardRule:
    limit: float

    def check(self, item: FallbackDeadLetterTier) -> list[str]:
        if item.visible and item.score > self.limit:
            return [f"score {item.score} exceeds {self.limit} while visible"]
        return []


@dataclass
class FallbackDeadLetterTierCodePrefixRule:
    prefix: str

    def check(self, item: FallbackDeadLetterTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackDeadLetterTierRequiredCodeRule:
    message: str

    def check(self, item: FallbackDeadLetterTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackDeadLetterTierRequiredLabelRule:
    message: str

    def check(self, item: FallbackDeadLetterTier) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackDeadLetterTierRequiredLocaleRule:
    message: str

    def check(self, item: FallbackDeadLetterTier) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackDeadLetterTierValidator:
    """Runs every rule of a fallback dead letter tier."""

    rules: list[FallbackDeadLetterTierRule]

    def validate(self, item: FallbackDeadLetterTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackDeadLetterTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackDeadLetterTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_dead_letter_tier_validator() -> FallbackDeadLetterTierValidator:
    return FallbackDeadLetterTierValidator(
        rules=[FallbackDeadLetterTierRequiredPartitionRule(message="fallback dead letter tier needs a value"), FallbackDeadLetterTierVisibleGuardRule(limit=8.5), FallbackDeadLetterTierCodePrefixRule(prefix="REF"), FallbackDeadLetterTierRequiredCodeRule(message="fallback dead letter tier needs an entry"), FallbackDeadLetterTierRequiredLabelRule(message="fallback dead letter tier needs a value"), FallbackDeadLetterTierRequiredLocaleRule(message="fallback dead letter tier needs this field")],
    )


class FallbackDeadLetterTierStore(Protocol):
    """Keeps fallback dead letter tiers by code."""

    def find(self, code: str) -> FallbackDeadLetterTier | None: ...

    def save(self, item: FallbackDeadLetterTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackDeadLetterTier]: ...


@dataclass
class MemoryFallbackDeadLetterTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackDeadLetterTier]
    order: list[str]

    def find(self, code: str) -> FallbackDeadLetterTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackDeadLetterTier) -> None:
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

    def list(self) -> list[FallbackDeadLetterTier]:
        out: list[FallbackDeadLetterTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_dead_letter_tier_store() -> FallbackDeadLetterTierStore:
    return MemoryFallbackDeadLetterTierStore(items={}, order=[])


@dataclass
class CachedFallbackDeadLetterTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackDeadLetterTierStore
    entries: dict[str, FallbackDeadLetterTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackDeadLetterTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackDeadLetterTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackDeadLetterTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackDeadLetterTier]:
        return self.inner.list()


def new_cached_fallback_dead_letter_tier_store(
    inner: MemoryFallbackDeadLetterTierStore,
    ttl: int,
    clock: Clock,
) -> FallbackDeadLetterTierStore:
    return CachedFallbackDeadLetterTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackDeadLetterTierQuery:
    """Selects fallback dead letter tiers. Empty fields match all."""

    locale: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackDeadLetterTier) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackDeadLetterTier]) -> list[FallbackDeadLetterTier]:
        matched: list[FallbackDeadLetterTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_dead_letter_tiers(
    store: FallbackDeadLetterTierStore,
    query: FallbackDeadLetterTierQuery,
) -> list[FallbackDeadLetterTier]:
    return query.apply(store.list())


class FallbackDeadLetterTierModifier(Protocol):
    """One step of the fallback dead letter tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackDeadLetterTier, value: float) -> float: ...


@dataclass
class CapFallbackDeadLetterTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackDeadLetterTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FallbackDeadLetterTierEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: FallbackDeadLetterTier, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class LocaleFallbackDeadLetterTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: FallbackDeadLetterTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredFallbackDeadLetterTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackDeadLetterTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedFallbackDeadLetterTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackDeadLetterTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumFallbackDeadLetterTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackDeadLetterTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FallbackDeadLetterTierEngine:
    """Runs the fallback dead letter tier steps in order and keeps a trace of each."""

    steps: list[FallbackDeadLetterTierModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackDeadLetterTier) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackDeadLetterTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_dead_letter_tier_engine(flags: Registry) -> FallbackDeadLetterTierEngine:
    return FallbackDeadLetterTierEngine(
        steps=[CapFallbackDeadLetterTierAdjuster(cap=46975.0), FallbackDeadLetterTierEndsAtOffsetAdjuster(weight=1.03), LocaleFallbackDeadLetterTierAdjuster(factors={"north": 1.04}), TieredFallbackDeadLetterTierAdjuster(bounds=[344.0, 1683.0, 7698.0], rates=[0.89, 0.82, 1.1]), FlaggedFallbackDeadLetterTierAdjuster(flags=flags, flag="fallback-dead-letter-tier-scheduled", percent=-7.2), MinimumFallbackDeadLetterTierAdjuster(minimum=17.0)],
        trace=[],
        floor=1.8,
        ceiling=31079.7,
    )


@dataclass
class FallbackDeadLetterTierView:
    """How screens and exports show a fallback dead letter tier."""

    code: str
    label: str
    visible: str
    partition: str
    approved_text: str
    locale_text: str
    active_text: str
    score: str
    ends_at: str
    reviewer: str
    status_label: str


def to_fallback_dead_letter_tier_view(item: FallbackDeadLetterTier) -> FallbackDeadLetterTierView:
    return FallbackDeadLetterTierView(
        code=truncate(item.code, 64),
        label=item.label,
        visible=f"{item.visible}",
        partition=item.partition,
        approved_text=f"{item.approved}",
        locale_text=item.locale,
        active_text=f"{item.active}",
        score=format(item.score, ".2f"),
        ends_at=str(item.ends_at),
        reviewer=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_dead_letter_tier_views(items: list[FallbackDeadLetterTier]) -> list[FallbackDeadLetterTierView]:
    views: list[FallbackDeadLetterTierView] = []
    for item in items:
        views.append(to_fallback_dead_letter_tier_view(item))
    return views


def sum_fallback_dead_letter_tier_view(view: FallbackDeadLetterTierView) -> float:
    parsed_score = float(view.score)
    parsed_ends_at = int(view.ends_at)
    return parsed_score + float(parsed_ends_at)


def merge_fallback_dead_letter_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_dead_letter_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.7
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_primary_schema_quotas_for_tier(items: list[PrimarySchemaQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_fallback_dead_letter_tiers_from_quota(items: list[PrimarySchemaQuota]) -> list[FallbackDeadLetterTier]:
    out: list[FallbackDeadLetterTier] = []
    for item in items:
        derived = new_fallback_dead_letter_tier(item.code + "-draft", item.label())
        out.append(derived)
    return out


def normalize_fallback_dead_letter_tier(item: FallbackDeadLetterTier) -> str:
    return normalize_default_schema_threshold_code(item.code)
