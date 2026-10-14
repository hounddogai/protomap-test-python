"""Pending variant claims: the record, its validation rules, stores, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.threshold.batched_exposure_checkpoint import (
    batched_exposure_checkpoint_weight,
)
from acme_data.domains.experimentation.exposure.threshold.global_exposure_threshold import GlobalExposureThreshold
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class PendingVariantClaimStatus(StrEnum):
    """Where a pending variant claim is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingVariantClaim:
    """The record of a pending variant claim and its current status."""

    code: str
    label: str
    region: str
    expires_at: int
    schema_version: int
    margin: float
    bytes_scanned: int
    reviewer: str
    segment: str
    name: str
    status: PendingVariantClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingVariantClaimStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingVariantClaimStatus) -> bool:
        match self.status:
            case PendingVariantClaimStatus.DRAFT:
                match next_:
                    case PendingVariantClaimStatus.ACTIVE | PendingVariantClaimStatus.CLOSED:
                        return True
                return False
            case PendingVariantClaimStatus.PENDING:
                return next_ == PendingVariantClaimStatus.ACTIVE or next_ == PendingVariantClaimStatus.CLOSED
            case PendingVariantClaimStatus.ACTIVE:
                return next_ == PendingVariantClaimStatus.SUSPENDED or next_ == PendingVariantClaimStatus.CLOSED
            case PendingVariantClaimStatus.SUSPENDED:
                match next_:
                    case PendingVariantClaimStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingVariantClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending variant claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_exposure(self) -> float:
        return round(float(self.bytes_scanned) * float(self.expires_at), 2)

    def copy(self) -> PendingVariantClaim:
        return PendingVariantClaim(
            code=self.code,
            label=self.label,
            region=self.region,
            expires_at=self.expires_at,
            schema_version=self.schema_version,
            margin=self.margin,
            bytes_scanned=self.bytes_scanned,
            reviewer=self.reviewer,
            segment=self.segment,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_pending_variant_claim(code: str, label: str) -> PendingVariantClaim:
    """Starts a pending variant claim in status draft."""
    return PendingVariantClaim(
        code=code,
        label=label,
        region="",
        expires_at=0,
        schema_version=0,
        margin=0.0,
        bytes_scanned=0,
        reviewer="",
        segment="",
        name="",
        status=PendingVariantClaimStatus.DRAFT,
    )


class PendingVariantClaimRule(Protocol):
    """A rule a pending variant claim must pass. Check returns its problems, or none."""

    def check(self, item: PendingVariantClaim) -> list[str]: ...


@dataclass
class PendingVariantClaimRequiredRegionRule:
    message: str

    def check(self, item: PendingVariantClaim) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingVariantClaimAllowedNameRule:
    allowed: list[str]

    def check(self, item: PendingVariantClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is above maximum"]
        return []


@dataclass
class PendingVariantClaimBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: PendingVariantClaim) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingVariantClaimRequiredReviewerRule:
    message: str

    def check(self, item: PendingVariantClaim) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingVariantClaimRegionLengthRule:
    max_length: int

    def check(self, item: PendingVariantClaim) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingVariantClaimSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: PendingVariantClaim) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class PendingVariantClaimValidator:
    """Runs every rule of a pending variant claim."""

    rules: list[PendingVariantClaimRule]

    def validate(self, item: PendingVariantClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingVariantClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingVariantClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_variant_claim_validator() -> PendingVariantClaimValidator:
    return PendingVariantClaimValidator(
        rules=[PendingVariantClaimRequiredRegionRule(message="pending variant claim needs an entry"), PendingVariantClaimAllowedNameRule(allowed=["capped"]), PendingVariantClaimBytesScannedRangeRule(min=64, max=1000), PendingVariantClaimRequiredReviewerRule(message="pending variant claim needs a value"), PendingVariantClaimRegionLengthRule(max_length=1000), PendingVariantClaimSchemaVersionRangeRule(min=80, max=86400)],
    )


class PendingVariantClaimStore(Protocol):
    """Keeps pending variant claims by code."""

    def find(self, code: str) -> PendingVariantClaim | None: ...

    def save(self, item: PendingVariantClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingVariantClaim]: ...


@dataclass
class MemoryPendingVariantClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingVariantClaim]
    order: list[str]

    def find(self, code: str) -> PendingVariantClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingVariantClaim) -> None:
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

    def list(self) -> list[PendingVariantClaim]:
        out: list[PendingVariantClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_variant_claim_store() -> PendingVariantClaimStore:
    return MemoryPendingVariantClaimStore(items={}, order=[])


@dataclass
class CachedPendingVariantClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingVariantClaimStore
    entries: dict[str, PendingVariantClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingVariantClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingVariantClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingVariantClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingVariantClaim]:
        return self.inner.list()


def new_cached_pending_variant_claim_store(
    inner: MemoryPendingVariantClaimStore,
    ttl: int,
    clock: Clock,
) -> PendingVariantClaimStore:
    return CachedPendingVariantClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingVariantClaimQuery:
    """Selects pending variant claims. Empty fields match all."""

    region: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingVariantClaim) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingVariantClaim]) -> list[PendingVariantClaim]:
        matched: list[PendingVariantClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_variant_claims(
    store: PendingVariantClaimStore,
    query: PendingVariantClaimQuery,
) -> list[PendingVariantClaim]:
    return query.apply(store.list())


class PendingVariantClaimFactor(Protocol):
    """One step of the pending variant claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingVariantClaim, value: float) -> float: ...


@dataclass
class CapPendingVariantClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingVariantClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PendingVariantClaimMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: PendingVariantClaim, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class FlaggedPendingVariantClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingVariantClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPendingVariantClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingVariantClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PendingVariantClaimEngine:
    """Runs the pending variant claim steps in order and keeps a trace of each."""

    steps: list[PendingVariantClaimFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PendingVariantClaim) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[PendingVariantClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_pending_variant_claim_engine(flags: Registry) -> PendingVariantClaimEngine:
    return PendingVariantClaimEngine(
        steps=[CapPendingVariantClaimAdjuster(cap=4641.0), PendingVariantClaimMarginOffsetAdjuster(weight=0.99), FlaggedPendingVariantClaimAdjuster(flags=flags, flag="pending-variant-claim-primary", percent=-9.7), TieredPendingVariantClaimAdjuster(bounds=[1979.0, 3723.0, 6605.0, 8410.0], rates=[1.08, 1.17, 0.89, 0.93])],
        trace=[],
        floor=4.3,
        ceiling=99291.2,
    )


def normalize_pending_variant_claim_code(code: str) -> str:
    """Puts a pending variant claim code in its canonical PVC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PVC-"):
        return clean
    return f"PVC-{clean.replace(' ', '-')}"


def pending_variant_claim_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_global_exposure_thresholds_for_claim(items: list[GlobalExposureThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_pending_variant_claims_from_threshold(items: list[GlobalExposureThreshold]) -> list[PendingVariantClaim]:
    out: list[PendingVariantClaim] = []
    for item in items:
        derived = new_pending_variant_claim(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def resolve_pending_variant_claim(item: PendingVariantClaim) -> float:
    return batched_exposure_checkpoint_weight(8, True)
