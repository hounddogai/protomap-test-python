"""Seasonal consumer lag manifests: the record, its validation rules, stores, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class SeasonalConsumerLagManifestStatus(StrEnum):
    """Where a seasonal consumer lag manifest is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SeasonalConsumerLagManifest:
    """A seasonal consumer lag manifest. Its code is unique within a tenant."""

    code: str
    name: str
    ends_at: int
    source: str
    drift: float
    currency: str
    priority: int
    status: SeasonalConsumerLagManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalConsumerLagManifestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SeasonalConsumerLagManifestStatus) -> bool:
        match self.status:
            case SeasonalConsumerLagManifestStatus.IDLE:
                match next_:
                    case SeasonalConsumerLagManifestStatus.STOPPED:
                        return True
                return False
            case SeasonalConsumerLagManifestStatus.WARMING:
                return next_ == SeasonalConsumerLagManifestStatus.READY
            case SeasonalConsumerLagManifestStatus.READY:
                match next_:
                    case SeasonalConsumerLagManifestStatus.DRAINING:
                        return True
                return False
            case SeasonalConsumerLagManifestStatus.DRAINING:
                match next_:
                    case SeasonalConsumerLagManifestStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalConsumerLagManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal consumer lag manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_load(self) -> float:
        return round(float(self.ends_at) + self.drift, 2)

    def copy(self) -> SeasonalConsumerLagManifest:
        return SeasonalConsumerLagManifest(
            code=self.code,
            name=self.name,
            ends_at=self.ends_at,
            source=self.source,
            drift=self.drift,
            currency=self.currency,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_seasonal_consumer_lag_manifest(code: str, name: str) -> SeasonalConsumerLagManifest:
    """Starts a seasonal consumer lag manifest in status idle."""
    return SeasonalConsumerLagManifest(
        code=code,
        name=name,
        ends_at=0,
        source="",
        drift=0.0,
        currency="",
        priority=0,
        status=SeasonalConsumerLagManifestStatus.IDLE,
    )


class SeasonalConsumerLagManifestRule(Protocol):
    """A rule a seasonal consumer lag manifest must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalConsumerLagManifest) -> list[str]: ...


@dataclass
class SeasonalConsumerLagManifestRequiredSourceRule:
    message: str

    def check(self, item: SeasonalConsumerLagManifest) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalConsumerLagManifestNameLengthRule:
    max_length: int

    def check(self, item: SeasonalConsumerLagManifest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalConsumerLagManifestSourceLengthRule:
    max_length: int

    def check(self, item: SeasonalConsumerLagManifest) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalConsumerLagManifestCurrencyLengthRule:
    max_length: int

    def check(self, item: SeasonalConsumerLagManifest) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalConsumerLagManifestAllowedCodeRule:
    allowed: list[str]

    def check(self, item: SeasonalConsumerLagManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class SeasonalConsumerLagManifestCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalConsumerLagManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalConsumerLagManifestValidator:
    """Runs every rule of a seasonal consumer lag manifest."""

    rules: list[SeasonalConsumerLagManifestRule]

    def validate(self, item: SeasonalConsumerLagManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalConsumerLagManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalConsumerLagManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_consumer_lag_manifest_validator() -> SeasonalConsumerLagManifestValidator:
    return SeasonalConsumerLagManifestValidator(
        rules=[SeasonalConsumerLagManifestRequiredSourceRule(message="seasonal consumer lag manifest needs an entry"), SeasonalConsumerLagManifestNameLengthRule(max_length=16), SeasonalConsumerLagManifestSourceLengthRule(max_length=32), SeasonalConsumerLagManifestCurrencyLengthRule(max_length=120), SeasonalConsumerLagManifestAllowedCodeRule(allowed=["scheduled", "default"]), SeasonalConsumerLagManifestCodePrefixRule(prefix="ACM")],
    )


class SeasonalConsumerLagManifestStore(Protocol):
    """Keeps seasonal consumer lag manifests by code."""

    def find(self, code: str) -> SeasonalConsumerLagManifest | None: ...

    def save(self, item: SeasonalConsumerLagManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalConsumerLagManifest]: ...


@dataclass
class MemorySeasonalConsumerLagManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalConsumerLagManifest]
    order: list[str]

    def find(self, code: str) -> SeasonalConsumerLagManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalConsumerLagManifest) -> None:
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

    def list(self) -> list[SeasonalConsumerLagManifest]:
        out: list[SeasonalConsumerLagManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_consumer_lag_manifest_store() -> SeasonalConsumerLagManifestStore:
    return MemorySeasonalConsumerLagManifestStore(items={}, order=[])


@dataclass
class CachedSeasonalConsumerLagManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalConsumerLagManifestStore
    entries: dict[str, SeasonalConsumerLagManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalConsumerLagManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalConsumerLagManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalConsumerLagManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalConsumerLagManifest]:
        return self.inner.list()


def new_cached_seasonal_consumer_lag_manifest_store(
    inner: MemorySeasonalConsumerLagManifestStore,
    ttl: int,
    clock: Clock,
) -> SeasonalConsumerLagManifestStore:
    return CachedSeasonalConsumerLagManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalConsumerLagManifestQuery:
    """Selects seasonal consumer lag manifests. Empty fields match all."""

    source: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalConsumerLagManifest) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalConsumerLagManifest]) -> list[SeasonalConsumerLagManifest]:
        matched: list[SeasonalConsumerLagManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_consumer_lag_manifests(
    store: SeasonalConsumerLagManifestStore,
    query: SeasonalConsumerLagManifestQuery,
) -> list[SeasonalConsumerLagManifest]:
    return query.apply(store.list())


def classify_seasonal_consumer_lag_manifest(score: float) -> str:
    """Names the band a seasonal consumer lag manifest score falls in."""
    if score < 3.4:
        return "minimal"
    if score < 19.2:
        return "high"
    if score < 19.7:
        return "critical"
    if score < 73.9:
        return "medium"
    return "low"


def normalize_seasonal_consumer_lag_manifest_code(code: str) -> str:
    """Puts a seasonal consumer lag manifest code in its canonical SCLM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCLM-"):
        return clean
    return f"SCLM-{clean.replace(' ', '-')}"


def seasonal_consumer_lag_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def seasonal_consumer_lag_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.79
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
