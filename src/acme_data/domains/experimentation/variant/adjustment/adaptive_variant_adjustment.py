"""Adaptive variant adjustments: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.audit.weighted_guardrail_segment import (
    WeightedGuardrailSegment,
    weighted_guardrail_segment_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class AdaptiveVariantAdjustmentStatus(StrEnum):
    """Where a adaptive variant adjustment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class AdaptiveVariantAdjustment:
    """The record of a adaptive variant adjustment and its current status."""

    code: str
    label: str
    schema_version: int
    country: str
    discount: float
    attempts: int
    expires_at: int
    approved: bool
    status: AdaptiveVariantAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveVariantAdjustmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveVariantAdjustmentStatus) -> bool:
        match self.status:
            case AdaptiveVariantAdjustmentStatus.NEW:
                return next_ == AdaptiveVariantAdjustmentStatus.FAILED
            case AdaptiveVariantAdjustmentStatus.QUEUED:
                match next_:
                    case AdaptiveVariantAdjustmentStatus.RUNNING:
                        return True
                return False
            case AdaptiveVariantAdjustmentStatus.RUNNING:
                return next_ == AdaptiveVariantAdjustmentStatus.DONE
            case AdaptiveVariantAdjustmentStatus.DONE:
                return next_ == AdaptiveVariantAdjustmentStatus.FAILED
        return False

    def move_to(self, next_: AdaptiveVariantAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive variant adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'adaptive variant adjustment'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(float(self.attempts) * self.discount, 2)

    def copy(self) -> AdaptiveVariantAdjustment:
        return AdaptiveVariantAdjustment(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            country=self.country,
            discount=self.discount,
            attempts=self.attempts,
            expires_at=self.expires_at,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_adaptive_variant_adjustment(code: str, label: str) -> AdaptiveVariantAdjustment:
    """Starts a adaptive variant adjustment in status new."""
    return AdaptiveVariantAdjustment(
        code=code,
        label=label,
        schema_version=0,
        country="",
        discount=0.0,
        attempts=0,
        expires_at=0,
        approved=False,
        status=AdaptiveVariantAdjustmentStatus.NEW,
    )


class AdaptiveVariantAdjustmentRule(Protocol):
    """A rule a adaptive variant adjustment must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveVariantAdjustment) -> list[str]: ...


@dataclass
class AdaptiveVariantAdjustmentApprovedGuardRule:
    limit: int

    def check(self, item: AdaptiveVariantAdjustment) -> list[str]:
        if item.approved and item.schema_version > self.limit:
            return [f"schema version {item.schema_version} exceeds {self.limit} while approved"]
        return []


@dataclass
class AdaptiveVariantAdjustmentRequiredCountryRule:
    message: str

    def check(self, item: AdaptiveVariantAdjustment) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveVariantAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveVariantAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveVariantAdjustmentAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AdaptiveVariantAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class AdaptiveVariantAdjustmentCountryLengthRule:
    max_length: int

    def check(self, item: AdaptiveVariantAdjustment) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveVariantAdjustmentValidator:
    """Runs every rule of a adaptive variant adjustment."""

    rules: list[AdaptiveVariantAdjustmentRule]

    def validate(self, item: AdaptiveVariantAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveVariantAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveVariantAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_variant_adjustment_validator() -> AdaptiveVariantAdjustmentValidator:
    return AdaptiveVariantAdjustmentValidator(
        rules=[AdaptiveVariantAdjustmentApprovedGuardRule(limit=120), AdaptiveVariantAdjustmentRequiredCountryRule(message="adaptive variant adjustment needs a value"), AdaptiveVariantAdjustmentRequiredCodeRule(message="adaptive variant adjustment needs an entry"), AdaptiveVariantAdjustmentAllowedCodeRule(allowed=[]), AdaptiveVariantAdjustmentCountryLengthRule(max_length=64)],
    )


class AdaptiveVariantAdjustmentStore(Protocol):
    """Keeps adaptive variant adjustments by code."""

    def find(self, code: str) -> AdaptiveVariantAdjustment | None: ...

    def save(self, item: AdaptiveVariantAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveVariantAdjustment]: ...


@dataclass
class MemoryAdaptiveVariantAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveVariantAdjustment]
    order: list[str]

    def find(self, code: str) -> AdaptiveVariantAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveVariantAdjustment) -> None:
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

    def list(self) -> list[AdaptiveVariantAdjustment]:
        out: list[AdaptiveVariantAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_variant_adjustment_store() -> AdaptiveVariantAdjustmentStore:
    return MemoryAdaptiveVariantAdjustmentStore(items={}, order=[])


@dataclass
class CachedAdaptiveVariantAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveVariantAdjustmentStore
    entries: dict[str, AdaptiveVariantAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveVariantAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveVariantAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveVariantAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveVariantAdjustment]:
        return self.inner.list()


def new_cached_adaptive_variant_adjustment_store(
    inner: MemoryAdaptiveVariantAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveVariantAdjustmentStore:
    return CachedAdaptiveVariantAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveVariantAdjustmentQuery:
    """Selects adaptive variant adjustments. Empty fields match all."""

    country: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveVariantAdjustment) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveVariantAdjustment]) -> list[AdaptiveVariantAdjustment]:
        matched: list[AdaptiveVariantAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_variant_adjustments(
    store: AdaptiveVariantAdjustmentStore,
    query: AdaptiveVariantAdjustmentQuery,
) -> list[AdaptiveVariantAdjustment]:
    return query.apply(store.list())


class AdaptiveVariantAdjustmentAdjuster(Protocol):
    """One step of the adaptive variant adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveVariantAdjustment, value: float) -> float: ...


@dataclass
class AdaptiveVariantAdjustmentExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: AdaptiveVariantAdjustment, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class FlaggedAdaptiveVariantAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveVariantAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAdaptiveVariantAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveVariantAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapAdaptiveVariantAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveVariantAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AdaptiveVariantAdjustmentEngine:
    """Runs the adaptive variant adjustment steps in order and keeps a trace of each."""

    steps: list[AdaptiveVariantAdjustmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveVariantAdjustment) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveVariantAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_variant_adjustment_engine(flags: Registry) -> AdaptiveVariantAdjustmentEngine:
    return AdaptiveVariantAdjustmentEngine(
        steps=[AdaptiveVariantAdjustmentExpiresAtOffsetAdjuster(weight=0.3), FlaggedAdaptiveVariantAdjustmentAdjuster(flags=flags, flag="adaptive-variant-adjustment-manual", percent=6.6), RoundingAdaptiveVariantAdjustmentAdjuster(step=0.1), CapAdaptiveVariantAdjustmentAdjuster(cap=49451.0)],
        trace=[],
        floor=2.9,
        ceiling=18159.9,
    )


@dataclass
class AdaptiveVariantAdjustmentView:
    """How screens and exports show a adaptive variant adjustment."""

    code_text: str
    label: str
    schema_version_text: str
    country: str
    discount_text: str
    attempts: str
    expires_at: str
    approved_text: str
    status_label: str


def to_adaptive_variant_adjustment_view(item: AdaptiveVariantAdjustment) -> AdaptiveVariantAdjustmentView:
    return AdaptiveVariantAdjustmentView(
        code_text=item.code,
        label=item.label,
        schema_version_text=str(item.schema_version),
        country=truncate(item.country, 120),
        discount_text=format(item.discount, ".2f"),
        attempts=str(item.attempts),
        expires_at=str(item.expires_at),
        approved_text=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_variant_adjustment_views(
    items: list[AdaptiveVariantAdjustment],
) -> list[AdaptiveVariantAdjustmentView]:
    views: list[AdaptiveVariantAdjustmentView] = []
    for item in items:
        views.append(to_adaptive_variant_adjustment_view(item))
    return views


def sum_adaptive_variant_adjustment_view(view: AdaptiveVariantAdjustmentView) -> float:
    parsed_schema_version = int(view.schema_version_text)
    parsed_discount = float(view.discount_text)
    parsed_attempts = int(view.attempts)
    return float(parsed_schema_version) + parsed_discount + float(parsed_attempts)


def adaptive_variant_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_adaptive_variant_adjustment_code(code: str) -> str:
    """Puts a adaptive variant adjustment code in its canonical AVA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AVA-"):
        return clean
    return f"AVA-{clean.replace(' ', '-')}"


def adaptive_variant_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.67
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def adaptive_variant_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def summarize_weighted_guardrail_segments_for_adjustment(items: list[WeightedGuardrailSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_adaptive_variant_adjustments_from_segment(
    items: list[WeightedGuardrailSegment],
) -> list[AdaptiveVariantAdjustment]:
    out: list[AdaptiveVariantAdjustment] = []
    for item in items:
        derived = new_adaptive_variant_adjustment(item.code + "-next", item.label())
        out.append(derived)
    return out


def balance_adaptive_variant_adjustment(item: AdaptiveVariantAdjustment) -> float:
    return weighted_guardrail_segment_weight(1, True)
