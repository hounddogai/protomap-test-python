"""Exposure overrides: the record, its validation rules, stores, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.preference.adaptive_guardrail_preference import (
    AdaptiveGuardrailPreference,
)
from acme_data.domains.experimentation.guardrail.preference.guardrail_window import guardrail_window_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class ExposureOverrideStatus(StrEnum):
    """Where a exposure override is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ExposureOverride:
    """A exposure override. Its code is unique within a tenant."""

    code: str
    name: str
    expires_at: int
    discount: float
    channel: str
    freshness_hours: int
    status: ExposureOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureOverrideStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ExposureOverrideStatus) -> bool:
        match self.status:
            case ExposureOverrideStatus.DRAFT:
                match next_:
                    case ExposureOverrideStatus.CLOSED:
                        return True
                return False
            case ExposureOverrideStatus.PENDING:
                return next_ == ExposureOverrideStatus.SUSPENDED
            case ExposureOverrideStatus.ACTIVE:
                return next_ == ExposureOverrideStatus.SUSPENDED or next_ == ExposureOverrideStatus.CLOSED
            case ExposureOverrideStatus.SUSPENDED:
                return next_ == ExposureOverrideStatus.CLOSED
        return False

    def move_to(self, next_: ExposureOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'exposure override'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.expires_at) - float(self.freshness_hours), 2)

    def copy(self) -> ExposureOverride:
        return ExposureOverride(
            code=self.code,
            name=self.name,
            expires_at=self.expires_at,
            discount=self.discount,
            channel=self.channel,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_exposure_override(code: str, name: str) -> ExposureOverride:
    """Starts a exposure override in status draft."""
    return ExposureOverride(
        code=code,
        name=name,
        expires_at=0,
        discount=0.0,
        channel="",
        freshness_hours=0,
        status=ExposureOverrideStatus.DRAFT,
    )


class ExposureOverrideRule(Protocol):
    """A rule a exposure override must pass. Check returns its problems, or none."""

    def check(self, item: ExposureOverride) -> list[str]: ...


@dataclass
class ExposureOverrideAllowedNameRule:
    allowed: list[str]

    def check(self, item: ExposureOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is not allowed"]
        return []


@dataclass
class ExposureOverrideChannelLengthRule:
    max_length: int

    def check(self, item: ExposureOverride) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureOverrideNameLengthRule:
    max_length: int

    def check(self, item: ExposureOverride) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureOverrideCodeLengthRule:
    max_length: int

    def check(self, item: ExposureOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureOverrideValidator:
    """Runs every rule of a exposure override."""

    rules: list[ExposureOverrideRule]

    def validate(self, item: ExposureOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExposureOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExposureOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_exposure_override_validator() -> ExposureOverrideValidator:
    return ExposureOverrideValidator(
        rules=[ExposureOverrideAllowedNameRule(allowed=["global"]), ExposureOverrideChannelLengthRule(max_length=80), ExposureOverrideNameLengthRule(max_length=255), ExposureOverrideCodeLengthRule(max_length=64)],
    )


class ExposureOverrideStore(Protocol):
    """Keeps exposure overrides by code."""

    def find(self, code: str) -> ExposureOverride | None: ...

    def save(self, item: ExposureOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExposureOverride]: ...


@dataclass
class MemoryExposureOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExposureOverride]
    order: list[str]

    def find(self, code: str) -> ExposureOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExposureOverride) -> None:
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

    def list(self) -> list[ExposureOverride]:
        out: list[ExposureOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_exposure_override_store() -> ExposureOverrideStore:
    return MemoryExposureOverrideStore(items={}, order=[])


@dataclass
class CachedExposureOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExposureOverrideStore
    entries: dict[str, ExposureOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExposureOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExposureOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExposureOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExposureOverride]:
        return self.inner.list()


def new_cached_exposure_override_store(
    inner: MemoryExposureOverrideStore,
    ttl: int,
    clock: Clock,
) -> ExposureOverrideStore:
    return CachedExposureOverrideStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExposureOverrideQuery:
    """Selects exposure overrides. Empty fields match all."""

    channel: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExposureOverride) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExposureOverride]) -> list[ExposureOverride]:
        matched: list[ExposureOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_exposure_overrides(store: ExposureOverrideStore, query: ExposureOverrideQuery) -> list[ExposureOverride]:
    return query.apply(store.list())


@dataclass
class ExposureOverrideView:
    """How screens and exports show a exposure override."""

    code: str
    name: str
    expires_at: str
    discount: str
    channel: str
    freshness_hours: str
    status_label: str


def to_exposure_override_view(item: ExposureOverride) -> ExposureOverrideView:
    return ExposureOverrideView(
        code=item.code,
        name=item.name,
        expires_at=str(item.expires_at),
        discount=format(item.discount, ".2f"),
        channel=truncate(item.channel, 40),
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_exposure_override_views(items: list[ExposureOverride]) -> list[ExposureOverrideView]:
    views: list[ExposureOverrideView] = []
    for item in items:
        views.append(to_exposure_override_view(item))
    return views


def sum_exposure_override_view(view: ExposureOverrideView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_discount = float(view.discount)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_expires_at) + parsed_discount + float(parsed_freshness_hours)


def exposure_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.87
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def exposure_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 20874.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 20874.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_adaptive_guardrail_preferences_for_override(
    items: list[AdaptiveGuardrailPreference],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_exposure_overrides_from_preference(items: list[AdaptiveGuardrailPreference]) -> list[ExposureOverride]:
    out: list[ExposureOverride] = []
    for item in items:
        derived = new_exposure_override(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def split_exposure_override(item: ExposureOverride) -> str:
    return guardrail_window_bucket(item.net_total())
