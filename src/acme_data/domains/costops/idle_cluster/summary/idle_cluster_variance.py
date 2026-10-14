"""Idle cluster variances: the record, its validation rules, stores, workflow, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.claim.manual_query_cost_target import manual_query_cost_target_weight
from acme_data.domains.costops.query_cost.claim.query_cost_claim import QueryCostClaim
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class IdleClusterVarianceStatus(StrEnum):
    """Where a idle cluster variance is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class IdleClusterVariance:
    """A idle cluster variance as the idle cluster team keeps it."""

    code: str
    label: str
    approved: bool
    region: str
    checksum: str
    timezone: str
    priority: int
    freshness_hours: int
    locale: str
    owner_id: str
    archived: bool
    status: IdleClusterVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterVarianceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterVarianceStatus) -> bool:
        match self.status:
            case IdleClusterVarianceStatus.OPEN:
                return next_ == IdleClusterVarianceStatus.IN_REVIEW or next_ == IdleClusterVarianceStatus.ARCHIVED
            case IdleClusterVarianceStatus.IN_REVIEW:
                return next_ == IdleClusterVarianceStatus.REOPENED or next_ == IdleClusterVarianceStatus.ARCHIVED
            case IdleClusterVarianceStatus.RESOLVED:
                match next_:
                    case IdleClusterVarianceStatus.REOPENED:
                        return True
                return False
            case IdleClusterVarianceStatus.REOPENED:
                return next_ == IdleClusterVarianceStatus.ARCHIVED
        return False

    def move_to(self, next_: IdleClusterVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_exposure(self) -> float:
        return round(float(self.freshness_hours) - float(self.priority), 2)

    def copy(self) -> IdleClusterVariance:
        return IdleClusterVariance(
            code=self.code,
            label=self.label,
            approved=self.approved,
            region=self.region,
            checksum=self.checksum,
            timezone=self.timezone,
            priority=self.priority,
            freshness_hours=self.freshness_hours,
            locale=self.locale,
            owner_id=self.owner_id,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_idle_cluster_variance(code: str, label: str) -> IdleClusterVariance:
    """Starts a idle cluster variance in status open."""
    return IdleClusterVariance(
        code=code,
        label=label,
        approved=False,
        region="",
        checksum="",
        timezone="",
        priority=0,
        freshness_hours=0,
        locale="",
        owner_id="",
        archived=False,
        status=IdleClusterVarianceStatus.OPEN,
    )


class IdleClusterVarianceRule(Protocol):
    """A rule a idle cluster variance must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterVariance) -> list[str]: ...


@dataclass
class IdleClusterVarianceFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: IdleClusterVariance) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IdleClusterVarianceCodePrefixRule:
    prefix: str

    def check(self, item: IdleClusterVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class IdleClusterVarianceRequiredCodeRule:
    message: str

    def check(self, item: IdleClusterVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterVarianceApprovedGuardRule:
    limit: int

    def check(self, item: IdleClusterVariance) -> list[str]:
        if item.approved and item.priority > self.limit:
            return [f"priority {item.priority} exceeds {self.limit} while approved"]
        return []


@dataclass
class IdleClusterVarianceValidator:
    """Runs every rule of a idle cluster variance."""

    rules: list[IdleClusterVarianceRule]

    def validate(self, item: IdleClusterVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: IdleClusterVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_variance_validator() -> IdleClusterVarianceValidator:
    return IdleClusterVarianceValidator(
        rules=[IdleClusterVarianceFreshnessHoursRangeRule(min=16, max=1000), IdleClusterVarianceCodePrefixRule(prefix="Q"), IdleClusterVarianceRequiredCodeRule(message="idle cluster variance needs this field"), IdleClusterVarianceApprovedGuardRule(limit=1000)],
    )


class IdleClusterVarianceStore(Protocol):
    """Keeps idle cluster variances by code."""

    def find(self, code: str) -> IdleClusterVariance | None: ...

    def save(self, item: IdleClusterVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IdleClusterVariance]: ...


@dataclass
class MemoryIdleClusterVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IdleClusterVariance]
    order: list[str]

    def find(self, code: str) -> IdleClusterVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IdleClusterVariance) -> None:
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

    def list(self) -> list[IdleClusterVariance]:
        out: list[IdleClusterVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_idle_cluster_variance_store() -> IdleClusterVarianceStore:
    return MemoryIdleClusterVarianceStore(items={}, order=[])


@dataclass
class CachedIdleClusterVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIdleClusterVarianceStore
    entries: dict[str, IdleClusterVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IdleClusterVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IdleClusterVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IdleClusterVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IdleClusterVariance]:
        return self.inner.list()


def new_cached_idle_cluster_variance_store(
    inner: MemoryIdleClusterVarianceStore,
    ttl: int,
    clock: Clock,
) -> IdleClusterVarianceStore:
    return CachedIdleClusterVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class IdleClusterVarianceQuery:
    """Selects idle cluster variances. Empty fields match all."""

    region: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: IdleClusterVariance) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IdleClusterVariance]) -> list[IdleClusterVariance]:
        matched: list[IdleClusterVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_idle_cluster_variances(
    store: IdleClusterVarianceStore,
    query: IdleClusterVarianceQuery,
) -> list[IdleClusterVariance]:
    return query.apply(store.list())


@dataclass
class IdleClusterVarianceManager:
    """Moves idle cluster variances through their life cycle and keeps a journal of what it did."""

    store: IdleClusterVarianceStore
    validator: IdleClusterVarianceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(IdleClusterVarianceStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IdleClusterVarianceStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_idle_cluster_variance_manager(store: IdleClusterVarianceStore, clock: Clock) -> IdleClusterVarianceManager:
    return IdleClusterVarianceManager(
        store=store,
        validator=default_idle_cluster_variance_validator(),
        clock=clock,
        journal=[],
    )


def classify_idle_cluster_variance(score: float) -> str:
    """Names the band a idle cluster variance score falls in."""
    if score < 4.9:
        return "critical"
    if score < 60.6:
        return "medium"
    if score < 69.4:
        return "high"
    if score < 95.4:
        return "ok"
    return "elevated"


def idle_cluster_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def merge_idle_cluster_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_query_cost_claims_for_variance(items: list[QueryCostClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_idle_cluster_variances_from_claim(items: list[QueryCostClaim]) -> list[IdleClusterVariance]:
    out: list[IdleClusterVariance] = []
    for item in items:
        derived = new_idle_cluster_variance(item.code + "-draft", item.label())
        out.append(derived)
    return out


def allocate_idle_cluster_variance(item: IdleClusterVariance) -> float:
    return manual_query_cost_target_weight(3, True)
