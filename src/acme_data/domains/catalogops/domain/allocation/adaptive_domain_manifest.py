"""Adaptive domain manifests: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.rollup.default_certification_bundle import (
    DefaultCertificationBundle,
)
from acme_data.domains.catalogops.certification.rollup.tiered_certification_rollup import (
    classify_tiered_certification_rollup,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class AdaptiveDomainManifestStatus(StrEnum):
    """Where a adaptive domain manifest is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AdaptiveDomainManifest:
    """A adaptive domain manifest as the domain team keeps it."""

    code: str
    label: str
    batch_size: int
    archived: bool
    region: str
    external_ref: str
    phone: str
    updated_at: int
    status: AdaptiveDomainManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveDomainManifestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveDomainManifestStatus) -> bool:
        match self.status:
            case AdaptiveDomainManifestStatus.CREATED:
                match next_:
                    case AdaptiveDomainManifestStatus.PUBLISHED:
                        return True
                return False
            case AdaptiveDomainManifestStatus.VALIDATED:
                return next_ == AdaptiveDomainManifestStatus.RETIRED
            case AdaptiveDomainManifestStatus.PUBLISHED:
                return next_ == AdaptiveDomainManifestStatus.RETIRED
        return False

    def move_to(self, next_: AdaptiveDomainManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive domain manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'adaptive domain manifest'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(float(self.updated_at) * float(self.batch_size), 2)

    def copy(self) -> AdaptiveDomainManifest:
        return AdaptiveDomainManifest(
            code=self.code,
            label=self.label,
            batch_size=self.batch_size,
            archived=self.archived,
            region=self.region,
            external_ref=self.external_ref,
            phone=self.phone,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_adaptive_domain_manifest(code: str, label: str) -> AdaptiveDomainManifest:
    """Starts a adaptive domain manifest in status created."""
    return AdaptiveDomainManifest(
        code=code,
        label=label,
        batch_size=0,
        archived=False,
        region="",
        external_ref="",
        phone="",
        updated_at=0,
        status=AdaptiveDomainManifestStatus.CREATED,
    )


class AdaptiveDomainManifestRule(Protocol):
    """A rule a adaptive domain manifest must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveDomainManifest) -> list[str]: ...


@dataclass
class AdaptiveDomainManifestRegionLengthRule:
    max_length: int

    def check(self, item: AdaptiveDomainManifest) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveDomainManifestRequiredExternalRefRule:
    message: str

    def check(self, item: AdaptiveDomainManifest) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveDomainManifestUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveDomainManifest) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveDomainManifestRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveDomainManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveDomainManifestBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveDomainManifest) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveDomainManifestValidator:
    """Runs every rule of a adaptive domain manifest."""

    rules: list[AdaptiveDomainManifestRule]

    def validate(self, item: AdaptiveDomainManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveDomainManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveDomainManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_domain_manifest_validator() -> AdaptiveDomainManifestValidator:
    return AdaptiveDomainManifestValidator(
        rules=[AdaptiveDomainManifestRegionLengthRule(max_length=32), AdaptiveDomainManifestRequiredExternalRefRule(message="adaptive domain manifest needs this field"), AdaptiveDomainManifestUpdatedAtRangeRule(min=32, max=255), AdaptiveDomainManifestRequiredCodeRule(message="adaptive domain manifest needs a value"), AdaptiveDomainManifestBatchSizeRangeRule(min=16, max=3600)],
    )


class AdaptiveDomainManifestStore(Protocol):
    """Keeps adaptive domain manifests by code."""

    def find(self, code: str) -> AdaptiveDomainManifest | None: ...

    def save(self, item: AdaptiveDomainManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveDomainManifest]: ...


@dataclass
class MemoryAdaptiveDomainManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveDomainManifest]
    order: list[str]

    def find(self, code: str) -> AdaptiveDomainManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveDomainManifest) -> None:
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

    def list(self) -> list[AdaptiveDomainManifest]:
        out: list[AdaptiveDomainManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_domain_manifest_store() -> AdaptiveDomainManifestStore:
    return MemoryAdaptiveDomainManifestStore(items={}, order=[])


@dataclass
class CachedAdaptiveDomainManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveDomainManifestStore
    entries: dict[str, AdaptiveDomainManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveDomainManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveDomainManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveDomainManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveDomainManifest]:
        return self.inner.list()


def new_cached_adaptive_domain_manifest_store(
    inner: MemoryAdaptiveDomainManifestStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveDomainManifestStore:
    return CachedAdaptiveDomainManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveDomainManifestQuery:
    """Selects adaptive domain manifests. Empty fields match all."""

    region: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveDomainManifest) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveDomainManifest]) -> list[AdaptiveDomainManifest]:
        matched: list[AdaptiveDomainManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_domain_manifests(
    store: AdaptiveDomainManifestStore,
    query: AdaptiveDomainManifestQuery,
) -> list[AdaptiveDomainManifest]:
    return query.apply(store.list())


class AdaptiveDomainManifestAdjuster(Protocol):
    """One step of the adaptive domain manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveDomainManifest, value: float) -> float: ...


@dataclass
class CapAdaptiveDomainManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveDomainManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredAdaptiveDomainManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveDomainManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AdaptiveDomainManifestBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: AdaptiveDomainManifest, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class AdaptiveDomainManifestEngine:
    """Runs the adaptive domain manifest steps in order and keeps a trace of each."""

    steps: list[AdaptiveDomainManifestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveDomainManifest) -> float:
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

    def evaluate_all(self, items: list[AdaptiveDomainManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_domain_manifest_engine() -> AdaptiveDomainManifestEngine:
    return AdaptiveDomainManifestEngine(
        steps=[CapAdaptiveDomainManifestAdjuster(cap=41467.0), TieredAdaptiveDomainManifestAdjuster(bounds=[1081.0, 1368.0, 6823.0], rates=[0.81, 1.19, 0.98]), AdaptiveDomainManifestBatchSizeOffsetAdjuster(weight=1.15)],
        trace=[],
        floor=0.9,
        ceiling=76469.8,
    )


@dataclass
class AdaptiveDomainManifestView:
    """How screens and exports show a adaptive domain manifest."""

    code: str
    label_text: str
    batch_size: str
    archived_text: str
    region: str
    external_ref: str
    phone_text: str
    updated_at: str
    status_label: str


def to_adaptive_domain_manifest_view(item: AdaptiveDomainManifest) -> AdaptiveDomainManifestView:
    return AdaptiveDomainManifestView(
        code=item.code,
        label_text=item.label,
        batch_size=str(item.batch_size),
        archived_text=f"{item.archived}",
        region=item.region,
        external_ref=truncate(item.external_ref, 40),
        phone_text=item.phone,
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_domain_manifest_views(items: list[AdaptiveDomainManifest]) -> list[AdaptiveDomainManifestView]:
    views: list[AdaptiveDomainManifestView] = []
    for item in items:
        views.append(to_adaptive_domain_manifest_view(item))
    return views


def sum_adaptive_domain_manifest_view(view: AdaptiveDomainManifestView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_updated_at = int(view.updated_at)
    return float(parsed_batch_size) + float(parsed_updated_at)


def adaptive_domain_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def adaptive_domain_manifest_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def adaptive_domain_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 79034.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 79034.0:
            break
        spent += amount
        accepted += 1
    return accepted


def adaptive_domain_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.09
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_default_certification_bundles_for_manifest(
    items: list[DefaultCertificationBundle],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_adaptive_domain_manifests_from_bundle(
    items: list[DefaultCertificationBundle],
) -> list[AdaptiveDomainManifest]:
    out: list[AdaptiveDomainManifest] = []
    for item in items:
        derived = new_adaptive_domain_manifest(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def reconcile_adaptive_domain_manifest(item: AdaptiveDomainManifest) -> str:
    return classify_tiered_certification_rollup(item.adjusted_volume())
