"""Capped storage tier variances: the record, its validation rules, stores, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.slot.warehouse_credit_bundle import WarehouseCreditBundle
from acme_data.domains.costops.warehouse_credit.slot.warehouse_credit_request import (
    classify_warehouse_credit_request,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class CappedStorageTierVarianceStatus(StrEnum):
    """Where a capped storage tier variance is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CappedStorageTierVariance:
    """One capped storage tier variance, with what the planners need to act on it."""

    code: str
    label: str
    approved: bool
    sample_rate: float
    starts_at: int
    version: int
    external_ref: str
    limit: int
    status: CappedStorageTierVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedStorageTierVarianceStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CappedStorageTierVarianceStatus) -> bool:
        match self.status:
            case CappedStorageTierVarianceStatus.IDLE:
                return next_ == CappedStorageTierVarianceStatus.READY or next_ == CappedStorageTierVarianceStatus.STOPPED
            case CappedStorageTierVarianceStatus.WARMING:
                match next_:
                    case CappedStorageTierVarianceStatus.READY | CappedStorageTierVarianceStatus.DRAINING:
                        return True
                return False
            case CappedStorageTierVarianceStatus.READY:
                return next_ == CappedStorageTierVarianceStatus.STOPPED
            case CappedStorageTierVarianceStatus.DRAINING:
                match next_:
                    case CappedStorageTierVarianceStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedStorageTierVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped storage tier variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{'capped storage tier variance'} {self.code}"

    def projected_exposure(self) -> float:
        return round(self.sample_rate + float(self.starts_at), 2)

    def copy(self) -> CappedStorageTierVariance:
        return CappedStorageTierVariance(
            code=self.code,
            label=self.label,
            approved=self.approved,
            sample_rate=self.sample_rate,
            starts_at=self.starts_at,
            version=self.version,
            external_ref=self.external_ref,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_capped_storage_tier_variance(code: str, label: str) -> CappedStorageTierVariance:
    """Starts a capped storage tier variance in status idle."""
    return CappedStorageTierVariance(
        code=code,
        label=label,
        approved=False,
        sample_rate=0.0,
        starts_at=0,
        version=0,
        external_ref="",
        limit=0,
        status=CappedStorageTierVarianceStatus.IDLE,
    )


class CappedStorageTierVarianceRule(Protocol):
    """A rule a capped storage tier variance must pass. Check returns its problems, or none."""

    def check(self, item: CappedStorageTierVariance) -> list[str]: ...


@dataclass
class CappedStorageTierVarianceRequiredExternalRefRule:
    message: str

    def check(self, item: CappedStorageTierVariance) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedStorageTierVarianceCodePrefixRule:
    prefix: str

    def check(self, item: CappedStorageTierVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedStorageTierVarianceRequiredLabelRule:
    message: str

    def check(self, item: CappedStorageTierVariance) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedStorageTierVarianceSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: CappedStorageTierVariance) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class CappedStorageTierVarianceApprovedGuardRule:
    limit: float

    def check(self, item: CappedStorageTierVariance) -> list[str]:
        if item.approved and item.sample_rate > self.limit:
            return [f"sample rate {item.sample_rate} exceeds {self.limit} while approved"]
        return []


@dataclass
class CappedStorageTierVarianceValidator:
    """Runs every rule of a capped storage tier variance."""

    rules: list[CappedStorageTierVarianceRule]

    def validate(self, item: CappedStorageTierVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedStorageTierVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedStorageTierVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_storage_tier_variance_validator() -> CappedStorageTierVarianceValidator:
    return CappedStorageTierVarianceValidator(
        rules=[CappedStorageTierVarianceRequiredExternalRefRule(message="capped storage tier variance needs a value"), CappedStorageTierVarianceCodePrefixRule(prefix="REF"), CappedStorageTierVarianceRequiredLabelRule(message="capped storage tier variance needs an entry"), CappedStorageTierVarianceSampleRateRangeRule(min=2.9, max=4427.4), CappedStorageTierVarianceApprovedGuardRule(limit=2.4)],
    )


class CappedStorageTierVarianceStore(Protocol):
    """Keeps capped storage tier variances by code."""

    def find(self, code: str) -> CappedStorageTierVariance | None: ...

    def save(self, item: CappedStorageTierVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedStorageTierVariance]: ...


@dataclass
class MemoryCappedStorageTierVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedStorageTierVariance]
    order: list[str]

    def find(self, code: str) -> CappedStorageTierVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedStorageTierVariance) -> None:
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

    def list(self) -> list[CappedStorageTierVariance]:
        out: list[CappedStorageTierVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_storage_tier_variance_store() -> CappedStorageTierVarianceStore:
    return MemoryCappedStorageTierVarianceStore(items={}, order=[])


@dataclass
class CachedCappedStorageTierVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedStorageTierVarianceStore
    entries: dict[str, CappedStorageTierVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedStorageTierVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedStorageTierVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedStorageTierVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedStorageTierVariance]:
        return self.inner.list()


def new_cached_capped_storage_tier_variance_store(
    inner: MemoryCappedStorageTierVarianceStore,
    ttl: int,
    clock: Clock,
) -> CappedStorageTierVarianceStore:
    return CachedCappedStorageTierVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedStorageTierVarianceQuery:
    """Selects capped storage tier variances. Empty fields match all."""

    label: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedStorageTierVariance) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedStorageTierVariance]) -> list[CappedStorageTierVariance]:
        matched: list[CappedStorageTierVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_storage_tier_variances(
    store: CappedStorageTierVarianceStore,
    query: CappedStorageTierVarianceQuery,
) -> list[CappedStorageTierVariance]:
    return query.apply(store.list())


@dataclass
class CappedStorageTierVarianceView:
    """How screens and exports show a capped storage tier variance."""

    code: str
    label: str
    approved: str
    sample_rate: str
    starts_at: str
    version: str
    external_ref: str
    limit_text: str
    status_label: str


def to_capped_storage_tier_variance_view(item: CappedStorageTierVariance) -> CappedStorageTierVarianceView:
    return CappedStorageTierVarianceView(
        code=item.code,
        label=truncate(item.label, 40),
        approved=f"{item.approved}",
        sample_rate=format(item.sample_rate, ".2f"),
        starts_at=str(item.starts_at),
        version=str(item.version),
        external_ref=item.external_ref,
        limit_text=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_capped_storage_tier_variance_views(
    items: list[CappedStorageTierVariance],
) -> list[CappedStorageTierVarianceView]:
    views: list[CappedStorageTierVarianceView] = []
    for item in items:
        views.append(to_capped_storage_tier_variance_view(item))
    return views


def sum_capped_storage_tier_variance_view(view: CappedStorageTierVarianceView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_starts_at = int(view.starts_at)
    parsed_version = int(view.version)
    return parsed_sample_rate + float(parsed_starts_at) + float(parsed_version)


@dataclass
class CappedStorageTierVarianceCoordinator:
    """Moves capped storage tier variances through their life cycle and keeps a journal of what it did."""

    store: CappedStorageTierVarianceStore
    validator: CappedStorageTierVarianceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped storage tier variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedStorageTierVarianceStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped storage tier variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedStorageTierVarianceStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_capped_storage_tier_variance_coordinator(
    store: CappedStorageTierVarianceStore,
    clock: Clock,
) -> CappedStorageTierVarianceCoordinator:
    return CappedStorageTierVarianceCoordinator(
        store=store,
        validator=default_capped_storage_tier_variance_validator(),
        clock=clock,
        journal=[],
    )


def capped_storage_tier_variance_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_capped_storage_tier_variance(score: float) -> str:
    """Names the band a capped storage tier variance score falls in."""
    if score < 23.2:
        return "low"
    if score < 47.6:
        return "critical"
    if score < 63.3:
        return "ok"
    if score < 73.0:
        return "minimal"
    return "watch"


def summarize_warehouse_credit_bundles_for_variance(items: list[WarehouseCreditBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_capped_storage_tier_variances_from_bundle(
    items: list[WarehouseCreditBundle],
) -> list[CappedStorageTierVariance]:
    out: list[CappedStorageTierVariance] = []
    for item in items:
        derived = new_capped_storage_tier_variance(item.code + "-plan", item.label())
        out.append(derived)
    return out


def merge_capped_storage_tier_variance(item: CappedStorageTierVariance) -> str:
    return classify_warehouse_credit_request(item.projected_exposure())
