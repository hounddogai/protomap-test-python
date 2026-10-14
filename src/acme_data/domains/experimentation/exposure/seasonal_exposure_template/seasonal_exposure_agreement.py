"""Seasonal exposure agreements: the record, its validation rules, stores, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.variant.variant_bundle.capped_variant_bundle import (
    capped_variant_bundle_bucket,
)
from acme_data.domains.experimentation.variant.variant_bundle.pending_variant_manifest import PendingVariantManifest
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class SeasonalExposureAgreementStatus(StrEnum):
    """Where a seasonal exposure agreement is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SeasonalExposureAgreement:
    """A seasonal exposure agreement as the exposure team keeps it."""

    code: str
    name: str
    quantity: int
    version: int
    updated_at: int
    window_days: int
    status: SeasonalExposureAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalExposureAgreementStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalExposureAgreementStatus) -> bool:
        match self.status:
            case SeasonalExposureAgreementStatus.CREATED:
                match next_:
                    case SeasonalExposureAgreementStatus.VALIDATED | SeasonalExposureAgreementStatus.PUBLISHED:
                        return True
                return False
            case SeasonalExposureAgreementStatus.VALIDATED:
                return next_ == SeasonalExposureAgreementStatus.PUBLISHED or next_ == SeasonalExposureAgreementStatus.RETIRED
            case SeasonalExposureAgreementStatus.PUBLISHED:
                return next_ == SeasonalExposureAgreementStatus.RETIRED
        return False

    def move_to(self, next_: SeasonalExposureAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal exposure agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_load(self) -> float:
        return round(float(self.window_days) - float(self.quantity), 2)

    def copy(self) -> SeasonalExposureAgreement:
        return SeasonalExposureAgreement(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            version=self.version,
            updated_at=self.updated_at,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_exposure_agreement(code: str, name: str) -> SeasonalExposureAgreement:
    """Starts a seasonal exposure agreement in status created."""
    return SeasonalExposureAgreement(
        code=code,
        name=name,
        quantity=0,
        version=0,
        updated_at=0,
        window_days=0,
        status=SeasonalExposureAgreementStatus.CREATED,
    )


class SeasonalExposureAgreementRule(Protocol):
    """A rule a seasonal exposure agreement must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalExposureAgreement) -> list[str]: ...


@dataclass
class SeasonalExposureAgreementUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalExposureAgreement) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalExposureAgreementNameLengthRule:
    max_length: int

    def check(self, item: SeasonalExposureAgreement) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalExposureAgreementAllowedNameRule:
    allowed: list[str]

    def check(self, item: SeasonalExposureAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is inconsistent"]
        return []


@dataclass
class SeasonalExposureAgreementValidator:
    """Runs every rule of a seasonal exposure agreement."""

    rules: list[SeasonalExposureAgreementRule]

    def validate(self, item: SeasonalExposureAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalExposureAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalExposureAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_exposure_agreement_validator() -> SeasonalExposureAgreementValidator:
    return SeasonalExposureAgreementValidator(
        rules=[SeasonalExposureAgreementUpdatedAtRangeRule(min=120, max=120), SeasonalExposureAgreementNameLengthRule(max_length=86400), SeasonalExposureAgreementAllowedNameRule(allowed=["lenient", "batched"])],
    )


class SeasonalExposureAgreementStore(Protocol):
    """Keeps seasonal exposure agreements by code."""

    def find(self, code: str) -> SeasonalExposureAgreement | None: ...

    def save(self, item: SeasonalExposureAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalExposureAgreement]: ...


@dataclass
class MemorySeasonalExposureAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalExposureAgreement]
    order: list[str]

    def find(self, code: str) -> SeasonalExposureAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalExposureAgreement) -> None:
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

    def list(self) -> list[SeasonalExposureAgreement]:
        out: list[SeasonalExposureAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_exposure_agreement_store() -> SeasonalExposureAgreementStore:
    return MemorySeasonalExposureAgreementStore(items={}, order=[])


@dataclass
class CachedSeasonalExposureAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalExposureAgreementStore
    entries: dict[str, SeasonalExposureAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalExposureAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalExposureAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalExposureAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalExposureAgreement]:
        return self.inner.list()


def new_cached_seasonal_exposure_agreement_store(
    inner: MemorySeasonalExposureAgreementStore,
    ttl: int,
    clock: Clock,
) -> SeasonalExposureAgreementStore:
    return CachedSeasonalExposureAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalExposureAgreementQuery:
    """Selects seasonal exposure agreements. Empty fields match all."""

    name: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalExposureAgreement) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalExposureAgreement]) -> list[SeasonalExposureAgreement]:
        matched: list[SeasonalExposureAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_exposure_agreements(
    store: SeasonalExposureAgreementStore,
    query: SeasonalExposureAgreementQuery,
) -> list[SeasonalExposureAgreement]:
    return query.apply(store.list())


def seasonal_exposure_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.93
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_seasonal_exposure_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def seasonal_exposure_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def seasonal_exposure_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 44547.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 44547.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_pending_variant_manifests_for_agreement(items: list[PendingVariantManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_seasonal_exposure_agreements_from_manifest(
    items: list[PendingVariantManifest],
) -> list[SeasonalExposureAgreement]:
    out: list[SeasonalExposureAgreement] = []
    for item in items:
        derived = new_seasonal_exposure_agreement(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def summarize_seasonal_exposure_agreement(item: SeasonalExposureAgreement) -> str:
    return capped_variant_bundle_bucket(item.projected_load())
