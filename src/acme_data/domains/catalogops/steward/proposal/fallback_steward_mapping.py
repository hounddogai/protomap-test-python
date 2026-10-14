"""Fallback steward mappings: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class FallbackStewardMappingStatus(StrEnum):
    """Where a fallback steward mapping is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FallbackStewardMapping:
    """One fallback steward mapping, with what the planners need to act on it."""

    code: str
    title: str
    timezone: str
    partition: str
    weight: float
    region: str
    bytes_scanned: int
    contact_email: str
    ratio: float
    freshness_hours: int
    status: FallbackStewardMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackStewardMappingStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FallbackStewardMappingStatus) -> bool:
        match self.status:
            case FallbackStewardMappingStatus.DRAFT:
                return next_ == FallbackStewardMappingStatus.SUSPENDED
            case FallbackStewardMappingStatus.PENDING:
                return next_ == FallbackStewardMappingStatus.ACTIVE or next_ == FallbackStewardMappingStatus.SUSPENDED
            case FallbackStewardMappingStatus.ACTIVE:
                return next_ == FallbackStewardMappingStatus.CLOSED
            case FallbackStewardMappingStatus.SUSPENDED:
                return next_ == FallbackStewardMappingStatus.CLOSED
        return False

    def move_to(self, next_: FallbackStewardMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback steward mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_exposure(self) -> float:
        return round(self.weight + self.ratio, 2)

    def copy(self) -> FallbackStewardMapping:
        return FallbackStewardMapping(
            code=self.code,
            title=self.title,
            timezone=self.timezone,
            partition=self.partition,
            weight=self.weight,
            region=self.region,
            bytes_scanned=self.bytes_scanned,
            contact_email=self.contact_email,
            ratio=self.ratio,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_fallback_steward_mapping(code: str, title: str) -> FallbackStewardMapping:
    """Starts a fallback steward mapping in status draft."""
    return FallbackStewardMapping(
        code=code,
        title=title,
        timezone="",
        partition="",
        weight=0.0,
        region="",
        bytes_scanned=0,
        contact_email="",
        ratio=0.0,
        freshness_hours=0,
        status=FallbackStewardMappingStatus.DRAFT,
    )


class FallbackStewardMappingRule(Protocol):
    """A rule a fallback steward mapping must pass. Check returns its problems, or none."""

    def check(self, item: FallbackStewardMapping) -> list[str]: ...


@dataclass
class FallbackStewardMappingTitleLengthRule:
    max_length: int

    def check(self, item: FallbackStewardMapping) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackStewardMappingCodePrefixRule:
    prefix: str

    def check(self, item: FallbackStewardMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackStewardMappingWeightRangeRule:
    min: float
    max: float

    def check(self, item: FallbackStewardMapping) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class FallbackStewardMappingTimezoneLengthRule:
    max_length: int

    def check(self, item: FallbackStewardMapping) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackStewardMappingValidator:
    """Runs every rule of a fallback steward mapping."""

    rules: list[FallbackStewardMappingRule]

    def validate(self, item: FallbackStewardMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackStewardMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackStewardMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_steward_mapping_validator() -> FallbackStewardMappingValidator:
    return FallbackStewardMappingValidator(
        rules=[FallbackStewardMappingTitleLengthRule(max_length=32), FallbackStewardMappingCodePrefixRule(prefix="Q"), FallbackStewardMappingWeightRangeRule(min=0.2, max=1067.4), FallbackStewardMappingTimezoneLengthRule(max_length=120)],
    )


class FallbackStewardMappingStore(Protocol):
    """Keeps fallback steward mappings by code."""

    def find(self, code: str) -> FallbackStewardMapping | None: ...

    def save(self, item: FallbackStewardMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackStewardMapping]: ...


@dataclass
class MemoryFallbackStewardMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackStewardMapping]
    order: list[str]

    def find(self, code: str) -> FallbackStewardMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackStewardMapping) -> None:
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

    def list(self) -> list[FallbackStewardMapping]:
        out: list[FallbackStewardMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_steward_mapping_store() -> FallbackStewardMappingStore:
    return MemoryFallbackStewardMappingStore(items={}, order=[])


@dataclass
class CachedFallbackStewardMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackStewardMappingStore
    entries: dict[str, FallbackStewardMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackStewardMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackStewardMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackStewardMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackStewardMapping]:
        return self.inner.list()


def new_cached_fallback_steward_mapping_store(
    inner: MemoryFallbackStewardMappingStore,
    ttl: int,
    clock: Clock,
) -> FallbackStewardMappingStore:
    return CachedFallbackStewardMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackStewardMappingQuery:
    """Selects fallback steward mappings. Empty fields match all."""

    region: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackStewardMapping) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackStewardMapping]) -> list[FallbackStewardMapping]:
        matched: list[FallbackStewardMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_steward_mappings(
    store: FallbackStewardMappingStore,
    query: FallbackStewardMappingQuery,
) -> list[FallbackStewardMapping]:
    return query.apply(store.list())


@dataclass
class FallbackStewardMappingView:
    """How screens and exports show a fallback steward mapping."""

    code: str
    title: str
    timezone: str
    partition: str
    weight: str
    region_text: str
    bytes_scanned: str
    contact_email: str
    ratio: str
    freshness_hours: str
    status_label: str


def to_fallback_steward_mapping_view(item: FallbackStewardMapping) -> FallbackStewardMappingView:
    return FallbackStewardMappingView(
        code=truncate(item.code, 64),
        title=item.title,
        timezone=item.timezone,
        partition=item.partition,
        weight=format(item.weight, ".2f"),
        region_text=truncate(item.region, 80),
        bytes_scanned=str(item.bytes_scanned),
        contact_email=item.contact_email,
        ratio=format(item.ratio, ".2f"),
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_steward_mapping_views(items: list[FallbackStewardMapping]) -> list[FallbackStewardMappingView]:
    views: list[FallbackStewardMappingView] = []
    for item in items:
        views.append(to_fallback_steward_mapping_view(item))
    return views


def sum_fallback_steward_mapping_view(view: FallbackStewardMappingView) -> float:
    parsed_weight = float(view.weight)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_ratio = float(view.ratio)
    return parsed_weight + float(parsed_bytes_scanned) + parsed_ratio


def probe_fallback_steward_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-steward-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def fallback_steward_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 61948.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 61948.0:
            break
        spent += amount
        accepted += 1
    return accepted


def fallback_steward_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.27
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_fallback_steward_mapping(score: float) -> str:
    """Names the band a fallback steward mapping score falls in."""
    if score < 50.1:
        return "critical"
    if score < 58.0:
        return "low"
    if score < 59.4:
        return "high"
    if score < 61.3:
        return "medium"
    return "minimal"
