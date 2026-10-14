"""Pending cache entry variances: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PendingCacheEntryVarianceStatus(StrEnum):
    """Where a pending cache entry variance is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PendingCacheEntryVariance:
    """A pending cache entry variance. Its code is unique within a tenant."""

    code: str
    title: str
    ends_at: int
    contact_email: str
    version: int
    schema_version: int
    owner_id: str
    weight: float
    cost: float
    created_at: int
    description: str
    status: PendingCacheEntryVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingCacheEntryVarianceStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PendingCacheEntryVarianceStatus) -> bool:
        match self.status:
            case PendingCacheEntryVarianceStatus.NEW:
                match next_:
                    case PendingCacheEntryVarianceStatus.DONE:
                        return True
                return False
            case PendingCacheEntryVarianceStatus.QUEUED:
                return next_ == PendingCacheEntryVarianceStatus.RUNNING or next_ == PendingCacheEntryVarianceStatus.DONE
            case PendingCacheEntryVarianceStatus.RUNNING:
                match next_:
                    case PendingCacheEntryVarianceStatus.DONE:
                        return True
                return False
            case PendingCacheEntryVarianceStatus.DONE:
                match next_:
                    case PendingCacheEntryVarianceStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingCacheEntryVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending cache entry variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_exposure(self) -> float:
        return round(float(self.schema_version) * float(self.version), 2)

    def copy(self) -> PendingCacheEntryVariance:
        return PendingCacheEntryVariance(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            contact_email=self.contact_email,
            version=self.version,
            schema_version=self.schema_version,
            owner_id=self.owner_id,
            weight=self.weight,
            cost=self.cost,
            created_at=self.created_at,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_cache_entry_variance(code: str, title: str) -> PendingCacheEntryVariance:
    """Starts a pending cache entry variance in status new."""
    return PendingCacheEntryVariance(
        code=code,
        title=title,
        ends_at=0,
        contact_email="",
        version=0,
        schema_version=0,
        owner_id="",
        weight=0.0,
        cost=0.0,
        created_at=0,
        description="",
        status=PendingCacheEntryVarianceStatus.NEW,
    )


class PendingCacheEntryVarianceRule(Protocol):
    """A rule a pending cache entry variance must pass. Check returns its problems, or none."""

    def check(self, item: PendingCacheEntryVariance) -> list[str]: ...


@dataclass
class PendingCacheEntryVarianceRequiredTitleRule:
    message: str

    def check(self, item: PendingCacheEntryVariance) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingCacheEntryVarianceTitleLengthRule:
    max_length: int

    def check(self, item: PendingCacheEntryVariance) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingCacheEntryVarianceCodePrefixRule:
    prefix: str

    def check(self, item: PendingCacheEntryVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingCacheEntryVarianceSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: PendingCacheEntryVariance) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingCacheEntryVarianceRequiredContactEmailRule:
    message: str

    def check(self, item: PendingCacheEntryVariance) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingCacheEntryVarianceOwnerIdLengthRule:
    max_length: int

    def check(self, item: PendingCacheEntryVariance) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingCacheEntryVarianceValidator:
    """Runs every rule of a pending cache entry variance."""

    rules: list[PendingCacheEntryVarianceRule]

    def validate(self, item: PendingCacheEntryVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingCacheEntryVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingCacheEntryVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_cache_entry_variance_validator() -> PendingCacheEntryVarianceValidator:
    return PendingCacheEntryVarianceValidator(
        rules=[PendingCacheEntryVarianceRequiredTitleRule(message="pending cache entry variance needs a value"), PendingCacheEntryVarianceTitleLengthRule(max_length=16), PendingCacheEntryVarianceCodePrefixRule(prefix="OPS"), PendingCacheEntryVarianceSchemaVersionRangeRule(min=16, max=3600), PendingCacheEntryVarianceRequiredContactEmailRule(message="pending cache entry variance needs an entry"), PendingCacheEntryVarianceOwnerIdLengthRule(max_length=120)],
    )


class PendingCacheEntryVarianceStore(Protocol):
    """Keeps pending cache entry variances by code."""

    def find(self, code: str) -> PendingCacheEntryVariance | None: ...

    def save(self, item: PendingCacheEntryVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingCacheEntryVariance]: ...


@dataclass
class MemoryPendingCacheEntryVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingCacheEntryVariance]
    order: list[str]

    def find(self, code: str) -> PendingCacheEntryVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingCacheEntryVariance) -> None:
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

    def list(self) -> list[PendingCacheEntryVariance]:
        out: list[PendingCacheEntryVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_cache_entry_variance_store() -> PendingCacheEntryVarianceStore:
    return MemoryPendingCacheEntryVarianceStore(items={}, order=[])


@dataclass
class CachedPendingCacheEntryVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingCacheEntryVarianceStore
    entries: dict[str, PendingCacheEntryVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingCacheEntryVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingCacheEntryVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingCacheEntryVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingCacheEntryVariance]:
        return self.inner.list()


def new_cached_pending_cache_entry_variance_store(
    inner: MemoryPendingCacheEntryVarianceStore,
    ttl: int,
    clock: Clock,
) -> PendingCacheEntryVarianceStore:
    return CachedPendingCacheEntryVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingCacheEntryVarianceQuery:
    """Selects pending cache entry variances. Empty fields match all."""

    title: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingCacheEntryVariance) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingCacheEntryVariance]) -> list[PendingCacheEntryVariance]:
        matched: list[PendingCacheEntryVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_cache_entry_variances(
    store: PendingCacheEntryVarianceStore,
    query: PendingCacheEntryVarianceQuery,
) -> list[PendingCacheEntryVariance]:
    return query.apply(store.list())


class PendingCacheEntryVarianceStep(Protocol):
    """One step of the pending cache entry variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingCacheEntryVariance, value: float) -> float: ...


@dataclass
class TieredPendingCacheEntryVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingCacheEntryVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentPendingCacheEntryVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingCacheEntryVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPendingCacheEntryVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingCacheEntryVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PendingCacheEntryVarianceEngine:
    """Runs the pending cache entry variance steps in order and keeps a trace of each."""

    steps: list[PendingCacheEntryVarianceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingCacheEntryVariance) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[PendingCacheEntryVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_cache_entry_variance_engine() -> PendingCacheEntryVarianceEngine:
    return PendingCacheEntryVarianceEngine(
        steps=[TieredPendingCacheEntryVarianceAdjuster(bounds=[5551.0, 7238.0], rates=[1.09, 1.16]), PercentPendingCacheEntryVarianceAdjuster(percent=-9.5), MinimumPendingCacheEntryVarianceAdjuster(minimum=3.0)],
        trace=[],
        floor=1.6,
        ceiling=71775.3,
    )


@dataclass
class PendingCacheEntryVarianceView:
    """How screens and exports show a pending cache entry variance."""

    code_text: str
    title: str
    ends_at: str
    contact_email_text: str
    version: str
    schema_version: str
    owner_id_text: str
    weight_text: str
    cost: str
    created_at: str
    description: str
    status_label: str


def to_pending_cache_entry_variance_view(item: PendingCacheEntryVariance) -> PendingCacheEntryVarianceView:
    return PendingCacheEntryVarianceView(
        code_text=item.code,
        title=truncate(item.title, 64),
        ends_at=str(item.ends_at),
        contact_email_text=item.contact_email,
        version=str(item.version),
        schema_version=str(item.schema_version),
        owner_id_text=truncate(item.owner_id, 40),
        weight_text=format(item.weight, ".2f"),
        cost=format(item.cost, ".2f"),
        created_at=str(item.created_at),
        description=item.description,
        status_label=f"{item.status}".upper(),
    )


def to_pending_cache_entry_variance_views(
    items: list[PendingCacheEntryVariance],
) -> list[PendingCacheEntryVarianceView]:
    views: list[PendingCacheEntryVarianceView] = []
    for item in items:
        views.append(to_pending_cache_entry_variance_view(item))
    return views


def sum_pending_cache_entry_variance_view(view: PendingCacheEntryVarianceView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_version = int(view.version)
    parsed_schema_version = int(view.schema_version)
    return float(parsed_ends_at) + float(parsed_version) + float(parsed_schema_version)


def probe_pending_cache_entry_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-cache-entry-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_pending_cache_entry_variance(score: float) -> str:
    """Names the band a pending cache entry variance score falls in."""
    if score < 33.3:
        return "critical"
    if score < 75.3:
        return "ok"
    if score < 91.9:
        return "watch"
    return "elevated"
