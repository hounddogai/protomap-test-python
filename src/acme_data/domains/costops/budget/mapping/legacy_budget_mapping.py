"""Legacy budget mappings: the record, its validation rules, stores, workflow, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.storage_tier.mapping.storage_tier_schedule import (
    StorageTierSchedule,
    storage_tier_schedule_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyBudgetMappingStatus(StrEnum):
    """Where a legacy budget mapping is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyBudgetMapping:
    """One legacy budget mapping, with what the planners need to act on it."""

    code: str
    title: str
    feature_name: str
    freshness_hours: int
    visible: bool
    rate: float
    segment: str
    accuracy: float
    status: LegacyBudgetMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyBudgetMappingStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyBudgetMappingStatus) -> bool:
        match self.status:
            case LegacyBudgetMappingStatus.NEW:
                match next_:
                    case LegacyBudgetMappingStatus.RUNNING | LegacyBudgetMappingStatus.FAILED:
                        return True
                return False
            case LegacyBudgetMappingStatus.QUEUED:
                return next_ == LegacyBudgetMappingStatus.RUNNING or next_ == LegacyBudgetMappingStatus.FAILED
            case LegacyBudgetMappingStatus.RUNNING:
                match next_:
                    case LegacyBudgetMappingStatus.DONE | LegacyBudgetMappingStatus.FAILED:
                        return True
                return False
            case LegacyBudgetMappingStatus.DONE:
                match next_:
                    case LegacyBudgetMappingStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyBudgetMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy budget mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_exposure(self) -> float:
        return round(self.accuracy * float(self.freshness_hours), 2)

    def copy(self) -> LegacyBudgetMapping:
        return LegacyBudgetMapping(
            code=self.code,
            title=self.title,
            feature_name=self.feature_name,
            freshness_hours=self.freshness_hours,
            visible=self.visible,
            rate=self.rate,
            segment=self.segment,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_legacy_budget_mapping(code: str, title: str) -> LegacyBudgetMapping:
    """Starts a legacy budget mapping in status new."""
    return LegacyBudgetMapping(
        code=code,
        title=title,
        feature_name="",
        freshness_hours=0,
        visible=False,
        rate=0.0,
        segment="",
        accuracy=0.0,
        status=LegacyBudgetMappingStatus.NEW,
    )


class LegacyBudgetMappingRule(Protocol):
    """A rule a legacy budget mapping must pass. Check returns its problems, or none."""

    def check(self, item: LegacyBudgetMapping) -> list[str]: ...


@dataclass
class LegacyBudgetMappingSegmentLengthRule:
    max_length: int

    def check(self, item: LegacyBudgetMapping) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyBudgetMappingFeatureNameLengthRule:
    max_length: int

    def check(self, item: LegacyBudgetMapping) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyBudgetMappingCodePrefixRule:
    prefix: str

    def check(self, item: LegacyBudgetMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyBudgetMappingTitleLengthRule:
    max_length: int

    def check(self, item: LegacyBudgetMapping) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyBudgetMappingVisibleGuardRule:
    limit: int

    def check(self, item: LegacyBudgetMapping) -> list[str]:
        if item.visible and item.freshness_hours > self.limit:
            return [f"freshness hours {item.freshness_hours} exceeds {self.limit} while visible"]
        return []


@dataclass
class LegacyBudgetMappingValidator:
    """Runs every rule of a legacy budget mapping."""

    rules: list[LegacyBudgetMappingRule]

    def validate(self, item: LegacyBudgetMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyBudgetMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyBudgetMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_budget_mapping_validator() -> LegacyBudgetMappingValidator:
    return LegacyBudgetMappingValidator(
        rules=[LegacyBudgetMappingSegmentLengthRule(max_length=16), LegacyBudgetMappingFeatureNameLengthRule(max_length=80), LegacyBudgetMappingCodePrefixRule(prefix="Q"), LegacyBudgetMappingTitleLengthRule(max_length=1000), LegacyBudgetMappingVisibleGuardRule(limit=255)],
    )


class LegacyBudgetMappingStore(Protocol):
    """Keeps legacy budget mappings by code."""

    def find(self, code: str) -> LegacyBudgetMapping | None: ...

    def save(self, item: LegacyBudgetMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyBudgetMapping]: ...


@dataclass
class MemoryLegacyBudgetMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyBudgetMapping]
    order: list[str]

    def find(self, code: str) -> LegacyBudgetMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyBudgetMapping) -> None:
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

    def list(self) -> list[LegacyBudgetMapping]:
        out: list[LegacyBudgetMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_budget_mapping_store() -> LegacyBudgetMappingStore:
    return MemoryLegacyBudgetMappingStore(items={}, order=[])


@dataclass
class CachedLegacyBudgetMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyBudgetMappingStore
    entries: dict[str, LegacyBudgetMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyBudgetMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyBudgetMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyBudgetMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyBudgetMapping]:
        return self.inner.list()


def new_cached_legacy_budget_mapping_store(
    inner: MemoryLegacyBudgetMappingStore,
    ttl: int,
    clock: Clock,
) -> LegacyBudgetMappingStore:
    return CachedLegacyBudgetMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyBudgetMappingQuery:
    """Selects legacy budget mappings. Empty fields match all."""

    segment: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyBudgetMapping) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyBudgetMapping]) -> list[LegacyBudgetMapping]:
        matched: list[LegacyBudgetMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_budget_mappings(
    store: LegacyBudgetMappingStore,
    query: LegacyBudgetMappingQuery,
) -> list[LegacyBudgetMapping]:
    return query.apply(store.list())


@dataclass
class LegacyBudgetMappingService:
    """Moves legacy budget mappings through their life cycle and keeps a journal of what it did."""

    store: LegacyBudgetMappingStore
    validator: LegacyBudgetMappingValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy budget mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyBudgetMappingStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy budget mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyBudgetMappingStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_legacy_budget_mapping_service(store: LegacyBudgetMappingStore, clock: Clock) -> LegacyBudgetMappingService:
    return LegacyBudgetMappingService(
        store=store,
        validator=default_legacy_budget_mapping_validator(),
        clock=clock,
        journal=[],
    )


def probe_legacy_budget_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-budget-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_budget_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 25511.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 25511.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_storage_tier_schedules_for_mapping(items: list[StorageTierSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_legacy_budget_mappings_from_schedule(items: list[StorageTierSchedule]) -> list[LegacyBudgetMapping]:
    out: list[LegacyBudgetMapping] = []
    for item in items:
        derived = new_legacy_budget_mapping(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def compute_legacy_budget_mapping(item: LegacyBudgetMapping) -> str:
    return storage_tier_schedule_bucket(item.net_exposure())
