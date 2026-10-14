"""Sync run tiers: the record, its validation rules, stores, calculation, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.budget.primary_mapping_window import PrimaryMappingWindow
from acme_data.domains.ingestion.mapping.budget.rolling_mapping_policy import normalize_rolling_mapping_policy_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class SyncRunTierStatus(StrEnum):
    """Where a sync run tier is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SyncRunTier:
    """A sync run tier as the sync run team keeps it."""

    code: str
    title: str
    reviewer: str
    null_ratio: float
    quantity: int
    priority: int
    status: SyncRunTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunTierStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SyncRunTierStatus) -> bool:
        match self.status:
            case SyncRunTierStatus.PROPOSED:
                match next_:
                    case SyncRunTierStatus.REJECTED | SyncRunTierStatus.WITHDRAWN:
                        return True
                return False
            case SyncRunTierStatus.APPROVED:
                return next_ == SyncRunTierStatus.REJECTED or next_ == SyncRunTierStatus.WITHDRAWN
            case SyncRunTierStatus.REJECTED:
                return next_ == SyncRunTierStatus.WITHDRAWN
        return False

    def move_to(self, next_: SyncRunTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_load(self) -> float:
        return round(float(self.quantity) + float(self.priority), 2)

    def copy(self) -> SyncRunTier:
        return SyncRunTier(
            code=self.code,
            title=self.title,
            reviewer=self.reviewer,
            null_ratio=self.null_ratio,
            quantity=self.quantity,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_sync_run_tier(code: str, title: str) -> SyncRunTier:
    """Starts a sync run tier in status proposed."""
    return SyncRunTier(
        code=code,
        title=title,
        reviewer="",
        null_ratio=0.0,
        quantity=0,
        priority=0,
        status=SyncRunTierStatus.PROPOSED,
    )


class SyncRunTierRule(Protocol):
    """A rule a sync run tier must pass. Check returns its problems, or none."""

    def check(self, item: SyncRunTier) -> list[str]: ...


@dataclass
class SyncRunTierCodeLengthRule:
    max_length: int

    def check(self, item: SyncRunTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunTierRequiredCodeRule:
    message: str

    def check(self, item: SyncRunTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunTierQuantityRangeRule:
    min: int
    max: int

    def check(self, item: SyncRunTier) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class SyncRunTierTitleLengthRule:
    max_length: int

    def check(self, item: SyncRunTier) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunTierReviewerLengthRule:
    max_length: int

    def check(self, item: SyncRunTier) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunTierRequiredTitleRule:
    message: str

    def check(self, item: SyncRunTier) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunTierValidator:
    """Runs every rule of a sync run tier."""

    rules: list[SyncRunTierRule]

    def validate(self, item: SyncRunTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SyncRunTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SyncRunTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_sync_run_tier_validator() -> SyncRunTierValidator:
    return SyncRunTierValidator(
        rules=[SyncRunTierCodeLengthRule(max_length=80), SyncRunTierRequiredCodeRule(message="sync run tier needs this field"), SyncRunTierQuantityRangeRule(min=16, max=80), SyncRunTierTitleLengthRule(max_length=3600), SyncRunTierReviewerLengthRule(max_length=1000), SyncRunTierRequiredTitleRule(message="sync run tier needs a value")],
    )


class SyncRunTierStore(Protocol):
    """Keeps sync run tiers by code."""

    def find(self, code: str) -> SyncRunTier | None: ...

    def save(self, item: SyncRunTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SyncRunTier]: ...


@dataclass
class MemorySyncRunTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SyncRunTier]
    order: list[str]

    def find(self, code: str) -> SyncRunTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SyncRunTier) -> None:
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

    def list(self) -> list[SyncRunTier]:
        out: list[SyncRunTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_sync_run_tier_store() -> SyncRunTierStore:
    return MemorySyncRunTierStore(items={}, order=[])


@dataclass
class CachedSyncRunTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySyncRunTierStore
    entries: dict[str, SyncRunTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SyncRunTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SyncRunTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SyncRunTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SyncRunTier]:
        return self.inner.list()


def new_cached_sync_run_tier_store(inner: MemorySyncRunTierStore, ttl: int, clock: Clock) -> SyncRunTierStore:
    return CachedSyncRunTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SyncRunTierQuery:
    """Selects sync run tiers. Empty fields match all."""

    title: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: SyncRunTier) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SyncRunTier]) -> list[SyncRunTier]:
        matched: list[SyncRunTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_sync_run_tiers(store: SyncRunTierStore, query: SyncRunTierQuery) -> list[SyncRunTier]:
    return query.apply(store.list())


class SyncRunTierStep(Protocol):
    """One step of the sync run tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SyncRunTier, value: float) -> float: ...


@dataclass
class PercentSyncRunTierAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SyncRunTier, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleSyncRunTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: SyncRunTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumSyncRunTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SyncRunTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedSyncRunTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SyncRunTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapSyncRunTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SyncRunTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SyncRunTierEngine:
    """Runs the sync run tier steps in order and keeps a trace of each."""

    steps: list[SyncRunTierStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SyncRunTier) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SyncRunTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_sync_run_tier_engine(flags: Registry) -> SyncRunTierEngine:
    return SyncRunTierEngine(
        steps=[PercentSyncRunTierAdjuster(percent=17.1), TitleSyncRunTierAdjuster(factors={"north": 1.1, "retail": 0.89, "central": 1.3}), MinimumSyncRunTierAdjuster(minimum=30.6), FlaggedSyncRunTierAdjuster(flags=flags, flag="sync-run-tier-rolling", percent=8.3), CapSyncRunTierAdjuster(cap=37082.0)],
        trace=[],
        floor=1.9,
        ceiling=23186.6,
    )


@dataclass
class SyncRunTierWorkflow:
    """Moves sync run tiers through their life cycle and keeps a journal of what it did."""

    store: SyncRunTierStore
    validator: SyncRunTierValidator
    clock: Clock
    journal: list[str]
    engine: SyncRunTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(SyncRunTierStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SyncRunTierStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run tier {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_sync_run_tier_workflow(store: SyncRunTierStore, clock: Clock, flags: Registry) -> SyncRunTierWorkflow:
    return SyncRunTierWorkflow(
        store=store,
        validator=default_sync_run_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_sync_run_tier_engine(flags),
    )


def sync_run_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.39
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_sync_run_tier(score: float) -> str:
    """Names the band a sync run tier score falls in."""
    if score < 20.3:
        return "critical"
    if score < 26.7:
        return "medium"
    if score < 52.8:
        return "ok"
    return "watch"


def merge_sync_run_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def sync_run_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def summarize_primary_mapping_windows_for_tier(items: list[PrimaryMappingWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_sync_run_tiers_from_window(items: list[PrimaryMappingWindow]) -> list[SyncRunTier]:
    out: list[SyncRunTier] = []
    for item in items:
        derived = new_sync_run_tier(item.code + "-copy", item.label())
        out.append(derived)
    return out


def settle_sync_run_tier(item: SyncRunTier) -> str:
    return normalize_rolling_mapping_policy_code(item.code)
