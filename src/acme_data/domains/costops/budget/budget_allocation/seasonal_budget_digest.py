"""Seasonal budget digests: the record, its validation rules, stores, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.forecast.idle_cluster_forecast import IdleClusterForecast
from acme_data.domains.costops.idle_cluster.forecast.regional_idle_cluster_reservation import (
    regional_idle_cluster_reservation_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SeasonalBudgetDigestStatus(StrEnum):
    """Where a seasonal budget digest is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SeasonalBudgetDigest:
    """A seasonal budget digest. Its code is unique within a tenant."""

    code: str
    title: str
    name: str
    margin: float
    active: bool
    contact_email: str
    region: str
    country: str
    status: SeasonalBudgetDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalBudgetDigestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SeasonalBudgetDigestStatus) -> bool:
        match self.status:
            case SeasonalBudgetDigestStatus.DRAFT:
                match next_:
                    case SeasonalBudgetDigestStatus.PENDING | SeasonalBudgetDigestStatus.ACTIVE:
                        return True
                return False
            case SeasonalBudgetDigestStatus.PENDING:
                match next_:
                    case SeasonalBudgetDigestStatus.ACTIVE | SeasonalBudgetDigestStatus.SUSPENDED:
                        return True
                return False
            case SeasonalBudgetDigestStatus.ACTIVE:
                match next_:
                    case SeasonalBudgetDigestStatus.SUSPENDED | SeasonalBudgetDigestStatus.CLOSED:
                        return True
                return False
            case SeasonalBudgetDigestStatus.SUSPENDED:
                match next_:
                    case SeasonalBudgetDigestStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalBudgetDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal budget digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'seasonal budget digest'} {self.code}"

    def measured_value(self) -> float:
        return self.margin

    def copy(self) -> SeasonalBudgetDigest:
        return SeasonalBudgetDigest(
            code=self.code,
            title=self.title,
            name=self.name,
            margin=self.margin,
            active=self.active,
            contact_email=self.contact_email,
            region=self.region,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_seasonal_budget_digest(code: str, title: str) -> SeasonalBudgetDigest:
    """Starts a seasonal budget digest in status draft."""
    return SeasonalBudgetDigest(
        code=code,
        title=title,
        name="",
        margin=0.0,
        active=False,
        contact_email="",
        region="",
        country="",
        status=SeasonalBudgetDigestStatus.DRAFT,
    )


class SeasonalBudgetDigestRule(Protocol):
    """A rule a seasonal budget digest must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalBudgetDigest) -> list[str]: ...


@dataclass
class SeasonalBudgetDigestActiveGuardRule:
    limit: float

    def check(self, item: SeasonalBudgetDigest) -> list[str]:
        if item.active and item.margin > self.limit:
            return [f"margin {item.margin} exceeds {self.limit} while active"]
        return []


@dataclass
class SeasonalBudgetDigestRequiredTitleRule:
    message: str

    def check(self, item: SeasonalBudgetDigest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalBudgetDigestCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalBudgetDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalBudgetDigestMarginRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalBudgetDigest) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalBudgetDigestValidator:
    """Runs every rule of a seasonal budget digest."""

    rules: list[SeasonalBudgetDigestRule]

    def validate(self, item: SeasonalBudgetDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalBudgetDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalBudgetDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_budget_digest_validator() -> SeasonalBudgetDigestValidator:
    return SeasonalBudgetDigestValidator(
        rules=[SeasonalBudgetDigestActiveGuardRule(limit=0.1), SeasonalBudgetDigestRequiredTitleRule(message="seasonal budget digest needs an entry"), SeasonalBudgetDigestCodePrefixRule(prefix="OPS"), SeasonalBudgetDigestMarginRangeRule(min=0.7, max=936.3)],
    )


class SeasonalBudgetDigestStore(Protocol):
    """Keeps seasonal budget digests by code."""

    def find(self, code: str) -> SeasonalBudgetDigest | None: ...

    def save(self, item: SeasonalBudgetDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalBudgetDigest]: ...


@dataclass
class MemorySeasonalBudgetDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalBudgetDigest]
    order: list[str]

    def find(self, code: str) -> SeasonalBudgetDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalBudgetDigest) -> None:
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

    def list(self) -> list[SeasonalBudgetDigest]:
        out: list[SeasonalBudgetDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_budget_digest_store() -> SeasonalBudgetDigestStore:
    return MemorySeasonalBudgetDigestStore(items={}, order=[])


@dataclass
class CachedSeasonalBudgetDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalBudgetDigestStore
    entries: dict[str, SeasonalBudgetDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalBudgetDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalBudgetDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalBudgetDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalBudgetDigest]:
        return self.inner.list()


def new_cached_seasonal_budget_digest_store(
    inner: MemorySeasonalBudgetDigestStore,
    ttl: int,
    clock: Clock,
) -> SeasonalBudgetDigestStore:
    return CachedSeasonalBudgetDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalBudgetDigestQuery:
    """Selects seasonal budget digests. Empty fields match all."""

    region: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalBudgetDigest) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalBudgetDigest]) -> list[SeasonalBudgetDigest]:
        matched: list[SeasonalBudgetDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_budget_digests(
    store: SeasonalBudgetDigestStore,
    query: SeasonalBudgetDigestQuery,
) -> list[SeasonalBudgetDigest]:
    return query.apply(store.list())


def merge_seasonal_budget_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_seasonal_budget_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-budget-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_idle_cluster_forecasts_for_digest(items: list[IdleClusterForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_seasonal_budget_digests_from_forecast(items: list[IdleClusterForecast]) -> list[SeasonalBudgetDigest]:
    out: list[SeasonalBudgetDigest] = []
    for item in items:
        derived = new_seasonal_budget_digest(item.code + "-copy", item.label())
        out.append(derived)
    return out


def plan_seasonal_budget_digest(item: SeasonalBudgetDigest) -> float:
    return regional_idle_cluster_reservation_weight(4, True)
