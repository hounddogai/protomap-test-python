"""Weighted guardrail overrides: the record, its validation rules, stores, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.allocation.global_exposure_segment import (
    global_exposure_segment_weight,
)
from acme_data.domains.experimentation.exposure.allocation.scheduled_exposure_record import ScheduledExposureRecord
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class WeightedGuardrailOverrideStatus(StrEnum):
    """Where a weighted guardrail override is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WeightedGuardrailOverride:
    """A weighted guardrail override as the guardrail team keeps it."""

    code: str
    name: str
    minimum: float
    maximum: float
    contact_email: str
    status: WeightedGuardrailOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedGuardrailOverrideStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WeightedGuardrailOverrideStatus) -> bool:
        match self.status:
            case WeightedGuardrailOverrideStatus.DRAFT:
                return next_ == WeightedGuardrailOverrideStatus.SUSPENDED
            case WeightedGuardrailOverrideStatus.PENDING:
                return next_ == WeightedGuardrailOverrideStatus.CLOSED
            case WeightedGuardrailOverrideStatus.ACTIVE:
                match next_:
                    case WeightedGuardrailOverrideStatus.SUSPENDED | WeightedGuardrailOverrideStatus.CLOSED:
                        return True
                return False
            case WeightedGuardrailOverrideStatus.SUSPENDED:
                return next_ == WeightedGuardrailOverrideStatus.CLOSED
        return False

    def move_to(self, next_: WeightedGuardrailOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted guardrail override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'weighted guardrail override'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.maximum * self.minimum, 2)

    def copy(self) -> WeightedGuardrailOverride:
        return WeightedGuardrailOverride(
            code=self.code,
            name=self.name,
            minimum=self.minimum,
            maximum=self.maximum,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_weighted_guardrail_override(code: str, name: str) -> WeightedGuardrailOverride:
    """Starts a weighted guardrail override in status draft."""
    return WeightedGuardrailOverride(
        code=code,
        name=name,
        minimum=0.0,
        maximum=0.0,
        contact_email="",
        status=WeightedGuardrailOverrideStatus.DRAFT,
    )


class WeightedGuardrailOverrideRule(Protocol):
    """A rule a weighted guardrail override must pass. Check returns its problems, or none."""

    def check(self, item: WeightedGuardrailOverride) -> list[str]: ...


@dataclass
class WeightedGuardrailOverrideCodePrefixRule:
    prefix: str

    def check(self, item: WeightedGuardrailOverride) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedGuardrailOverrideRequiredNameRule:
    message: str

    def check(self, item: WeightedGuardrailOverride) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedGuardrailOverrideRequiredContactEmailRule:
    message: str

    def check(self, item: WeightedGuardrailOverride) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedGuardrailOverrideAllowedNameRule:
    allowed: list[str]

    def check(self, item: WeightedGuardrailOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is inconsistent"]
        return []


@dataclass
class WeightedGuardrailOverrideValidator:
    """Runs every rule of a weighted guardrail override."""

    rules: list[WeightedGuardrailOverrideRule]

    def validate(self, item: WeightedGuardrailOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedGuardrailOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedGuardrailOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_guardrail_override_validator() -> WeightedGuardrailOverrideValidator:
    return WeightedGuardrailOverrideValidator(
        rules=[WeightedGuardrailOverrideCodePrefixRule(prefix="ACM"), WeightedGuardrailOverrideRequiredNameRule(message="weighted guardrail override needs this field"), WeightedGuardrailOverrideRequiredContactEmailRule(message="weighted guardrail override needs an entry"), WeightedGuardrailOverrideAllowedNameRule(allowed=["pending", "global", "legacy"])],
    )


class WeightedGuardrailOverrideStore(Protocol):
    """Keeps weighted guardrail overrides by code."""

    def find(self, code: str) -> WeightedGuardrailOverride | None: ...

    def save(self, item: WeightedGuardrailOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedGuardrailOverride]: ...


@dataclass
class MemoryWeightedGuardrailOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedGuardrailOverride]
    order: list[str]

    def find(self, code: str) -> WeightedGuardrailOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedGuardrailOverride) -> None:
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

    def list(self) -> list[WeightedGuardrailOverride]:
        out: list[WeightedGuardrailOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_guardrail_override_store() -> WeightedGuardrailOverrideStore:
    return MemoryWeightedGuardrailOverrideStore(items={}, order=[])


@dataclass
class CachedWeightedGuardrailOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedGuardrailOverrideStore
    entries: dict[str, WeightedGuardrailOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedGuardrailOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedGuardrailOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedGuardrailOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedGuardrailOverride]:
        return self.inner.list()


def new_cached_weighted_guardrail_override_store(
    inner: MemoryWeightedGuardrailOverrideStore,
    ttl: int,
    clock: Clock,
) -> WeightedGuardrailOverrideStore:
    return CachedWeightedGuardrailOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedGuardrailOverrideQuery:
    """Selects weighted guardrail overrides. Empty fields match all."""

    name: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedGuardrailOverride) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedGuardrailOverride]) -> list[WeightedGuardrailOverride]:
        matched: list[WeightedGuardrailOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_guardrail_overrides(
    store: WeightedGuardrailOverrideStore,
    query: WeightedGuardrailOverrideQuery,
) -> list[WeightedGuardrailOverride]:
    return query.apply(store.list())


@dataclass
class WeightedGuardrailOverrideView:
    """How screens and exports show a weighted guardrail override."""

    code: str
    name: str
    minimum: str
    maximum: str
    contact_email: str
    status_label: str


def to_weighted_guardrail_override_view(item: WeightedGuardrailOverride) -> WeightedGuardrailOverrideView:
    return WeightedGuardrailOverrideView(
        code=item.code,
        name=item.name,
        minimum=format(item.minimum, ".2f"),
        maximum=format(item.maximum, ".2f"),
        contact_email=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_guardrail_override_views(
    items: list[WeightedGuardrailOverride],
) -> list[WeightedGuardrailOverrideView]:
    views: list[WeightedGuardrailOverrideView] = []
    for item in items:
        views.append(to_weighted_guardrail_override_view(item))
    return views


def sum_weighted_guardrail_override_view(view: WeightedGuardrailOverrideView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_maximum = float(view.maximum)
    return parsed_minimum + parsed_maximum


def probe_weighted_guardrail_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-guardrail-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_weighted_guardrail_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def weighted_guardrail_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.08
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def weighted_guardrail_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 37895.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 37895.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_scheduled_exposure_records_for_override(items: list[ScheduledExposureRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_weighted_guardrail_overrides_from_record(
    items: list[ScheduledExposureRecord],
) -> list[WeightedGuardrailOverride]:
    out: list[WeightedGuardrailOverride] = []
    for item in items:
        derived = new_weighted_guardrail_override(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def allocate_weighted_guardrail_override(item: WeightedGuardrailOverride) -> float:
    return global_exposure_segment_weight(9, True)
