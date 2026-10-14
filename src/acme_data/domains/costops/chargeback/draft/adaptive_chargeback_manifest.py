"""Adaptive chargeback manifests: the record, its validation rules, stores, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class AdaptiveChargebackManifestStatus(StrEnum):
    """Where a adaptive chargeback manifest is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AdaptiveChargebackManifest:
    """One adaptive chargeback manifest, with what the planners need to act on it."""

    code: str
    title: str
    pinned: bool
    tags: list[str]
    unit: str
    maximum: float
    batch_size: int
    phone: str
    expires_at: int
    drift: float
    status: AdaptiveChargebackManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveChargebackManifestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveChargebackManifestStatus) -> bool:
        match self.status:
            case AdaptiveChargebackManifestStatus.OPEN:
                match next_:
                    case AdaptiveChargebackManifestStatus.IN_REVIEW:
                        return True
                return False
            case AdaptiveChargebackManifestStatus.IN_REVIEW:
                match next_:
                    case AdaptiveChargebackManifestStatus.RESOLVED:
                        return True
                return False
            case AdaptiveChargebackManifestStatus.RESOLVED:
                match next_:
                    case AdaptiveChargebackManifestStatus.REOPENED | AdaptiveChargebackManifestStatus.ARCHIVED:
                        return True
                return False
            case AdaptiveChargebackManifestStatus.REOPENED:
                match next_:
                    case AdaptiveChargebackManifestStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveChargebackManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive chargeback manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_exposure(self) -> float:
        return round(float(self.expires_at) * self.maximum, 2)

    def copy(self) -> AdaptiveChargebackManifest:
        return AdaptiveChargebackManifest(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            tags=self.tags,
            unit=self.unit,
            maximum=self.maximum,
            batch_size=self.batch_size,
            phone=self.phone,
            expires_at=self.expires_at,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_adaptive_chargeback_manifest(code: str, title: str) -> AdaptiveChargebackManifest:
    """Starts a adaptive chargeback manifest in status open."""
    return AdaptiveChargebackManifest(
        code=code,
        title=title,
        pinned=False,
        tags=[],
        unit="",
        maximum=0.0,
        batch_size=0,
        phone="",
        expires_at=0,
        drift=0.0,
        status=AdaptiveChargebackManifestStatus.OPEN,
    )


class AdaptiveChargebackManifestRule(Protocol):
    """A rule a adaptive chargeback manifest must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveChargebackManifest) -> list[str]: ...


@dataclass
class AdaptiveChargebackManifestDriftRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveChargebackManifest) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveChargebackManifestRequiredTitleRule:
    message: str

    def check(self, item: AdaptiveChargebackManifest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveChargebackManifestCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveChargebackManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveChargebackManifestValidator:
    """Runs every rule of a adaptive chargeback manifest."""

    rules: list[AdaptiveChargebackManifestRule]

    def validate(self, item: AdaptiveChargebackManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveChargebackManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveChargebackManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_chargeback_manifest_validator() -> AdaptiveChargebackManifestValidator:
    return AdaptiveChargebackManifestValidator(
        rules=[AdaptiveChargebackManifestDriftRangeRule(min=6.5, max=4489.5), AdaptiveChargebackManifestRequiredTitleRule(message="adaptive chargeback manifest needs this field"), AdaptiveChargebackManifestCodePrefixRule(prefix="Q")],
    )


class AdaptiveChargebackManifestStore(Protocol):
    """Keeps adaptive chargeback manifests by code."""

    def find(self, code: str) -> AdaptiveChargebackManifest | None: ...

    def save(self, item: AdaptiveChargebackManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveChargebackManifest]: ...


@dataclass
class MemoryAdaptiveChargebackManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveChargebackManifest]
    order: list[str]

    def find(self, code: str) -> AdaptiveChargebackManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveChargebackManifest) -> None:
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

    def list(self) -> list[AdaptiveChargebackManifest]:
        out: list[AdaptiveChargebackManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_chargeback_manifest_store() -> AdaptiveChargebackManifestStore:
    return MemoryAdaptiveChargebackManifestStore(items={}, order=[])


@dataclass
class CachedAdaptiveChargebackManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveChargebackManifestStore
    entries: dict[str, AdaptiveChargebackManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveChargebackManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveChargebackManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveChargebackManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveChargebackManifest]:
        return self.inner.list()


def new_cached_adaptive_chargeback_manifest_store(
    inner: MemoryAdaptiveChargebackManifestStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveChargebackManifestStore:
    return CachedAdaptiveChargebackManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveChargebackManifestQuery:
    """Selects adaptive chargeback manifests. Empty fields match all."""

    unit: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveChargebackManifest) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveChargebackManifest]) -> list[AdaptiveChargebackManifest]:
        matched: list[AdaptiveChargebackManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_chargeback_manifests(
    store: AdaptiveChargebackManifestStore,
    query: AdaptiveChargebackManifestQuery,
) -> list[AdaptiveChargebackManifest]:
    return query.apply(store.list())


def adaptive_chargeback_manifest_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_adaptive_chargeback_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-chargeback-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_adaptive_chargeback_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
