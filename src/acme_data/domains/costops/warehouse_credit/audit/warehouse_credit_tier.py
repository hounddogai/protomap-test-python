"""Warehouse credit tiers: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.window.idle_cluster_budget import (
    IdleClusterBudget,
    normalize_idle_cluster_budget_code,
)
from acme_data.domains.costops.warehouse_credit.notice.warehouse_credit_entry import warehouse_credit_entry_weight
from acme_data.domains.costops.warehouse_credit.notice.warehouse_credit_notice import WarehouseCreditNotice
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class WarehouseCreditTierStatus(StrEnum):
    """Where a warehouse credit tier is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class WarehouseCreditTier:
    """The record of a warehouse credit tier and its current status."""

    code: str
    title: str
    job_id: str
    name: str
    priority: int
    unit: str
    duration_minutes: int
    status: WarehouseCreditTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditTierStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditTierStatus) -> bool:
        match self.status:
            case WarehouseCreditTierStatus.NEW:
                return next_ == WarehouseCreditTierStatus.DONE or next_ == WarehouseCreditTierStatus.FAILED
            case WarehouseCreditTierStatus.QUEUED:
                return next_ == WarehouseCreditTierStatus.DONE or next_ == WarehouseCreditTierStatus.FAILED
            case WarehouseCreditTierStatus.RUNNING:
                return next_ == WarehouseCreditTierStatus.DONE
            case WarehouseCreditTierStatus.DONE:
                return next_ == WarehouseCreditTierStatus.FAILED
        return False

    def move_to(self, next_: WarehouseCreditTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_volume(self) -> float:
        return round(float(self.duration_minutes) * float(self.priority), 2)

    def copy(self) -> WarehouseCreditTier:
        return WarehouseCreditTier(
            code=self.code,
            title=self.title,
            job_id=self.job_id,
            name=self.name,
            priority=self.priority,
            unit=self.unit,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_warehouse_credit_tier(code: str, title: str) -> WarehouseCreditTier:
    """Starts a warehouse credit tier in status new."""
    return WarehouseCreditTier(
        code=code,
        title=title,
        job_id="",
        name="",
        priority=0,
        unit="",
        duration_minutes=0,
        status=WarehouseCreditTierStatus.NEW,
    )


class WarehouseCreditTierRule(Protocol):
    """A rule a warehouse credit tier must pass. Check returns its problems, or none."""

    def check(self, item: WarehouseCreditTier) -> list[str]: ...


@dataclass
class WarehouseCreditTierDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: WarehouseCreditTier) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WarehouseCreditTierAllowedTitleRule:
    allowed: list[str]

    def check(self, item: WarehouseCreditTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is missing"]
        return []


@dataclass
class WarehouseCreditTierJobIdLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditTier) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditTierCodeLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditTierRequiredJobIdRule:
    message: str

    def check(self, item: WarehouseCreditTier) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditTierRequiredTitleRule:
    message: str

    def check(self, item: WarehouseCreditTier) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditTierValidator:
    """Runs every rule of a warehouse credit tier."""

    rules: list[WarehouseCreditTierRule]

    def validate(self, item: WarehouseCreditTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WarehouseCreditTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WarehouseCreditTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_warehouse_credit_tier_validator() -> WarehouseCreditTierValidator:
    return WarehouseCreditTierValidator(
        rules=[WarehouseCreditTierDurationMinutesRangeRule(min=64, max=3600), WarehouseCreditTierAllowedTitleRule(allowed=["pending", "capped", "legacy"]), WarehouseCreditTierJobIdLengthRule(max_length=120), WarehouseCreditTierCodeLengthRule(max_length=64), WarehouseCreditTierRequiredJobIdRule(message="warehouse credit tier needs an entry"), WarehouseCreditTierRequiredTitleRule(message="warehouse credit tier needs this field")],
    )


class WarehouseCreditTierStore(Protocol):
    """Keeps warehouse credit tiers by code."""

    def find(self, code: str) -> WarehouseCreditTier | None: ...

    def save(self, item: WarehouseCreditTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WarehouseCreditTier]: ...


@dataclass
class MemoryWarehouseCreditTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WarehouseCreditTier]
    order: list[str]

    def find(self, code: str) -> WarehouseCreditTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WarehouseCreditTier) -> None:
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

    def list(self) -> list[WarehouseCreditTier]:
        out: list[WarehouseCreditTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_warehouse_credit_tier_store() -> WarehouseCreditTierStore:
    return MemoryWarehouseCreditTierStore(items={}, order=[])


@dataclass
class CachedWarehouseCreditTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWarehouseCreditTierStore
    entries: dict[str, WarehouseCreditTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WarehouseCreditTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WarehouseCreditTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WarehouseCreditTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WarehouseCreditTier]:
        return self.inner.list()


def new_cached_warehouse_credit_tier_store(
    inner: MemoryWarehouseCreditTierStore,
    ttl: int,
    clock: Clock,
) -> WarehouseCreditTierStore:
    return CachedWarehouseCreditTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WarehouseCreditTierQuery:
    """Selects warehouse credit tiers. Empty fields match all."""

    unit: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: WarehouseCreditTier) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WarehouseCreditTier]) -> list[WarehouseCreditTier]:
        matched: list[WarehouseCreditTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_warehouse_credit_tiers(
    store: WarehouseCreditTierStore,
    query: WarehouseCreditTierQuery,
) -> list[WarehouseCreditTier]:
    return query.apply(store.list())


class WarehouseCreditTierStep(Protocol):
    """One step of the warehouse credit tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WarehouseCreditTier, value: float) -> float: ...


@dataclass
class MinimumWarehouseCreditTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WarehouseCreditTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapWarehouseCreditTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WarehouseCreditTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentWarehouseCreditTierAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WarehouseCreditTier, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredWarehouseCreditTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WarehouseCreditTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedWarehouseCreditTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WarehouseCreditTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WarehouseCreditTierDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: WarehouseCreditTier, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class WarehouseCreditTierEngine:
    """Runs the warehouse credit tier steps in order and keeps a trace of each."""

    steps: list[WarehouseCreditTierStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WarehouseCreditTier) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WarehouseCreditTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_warehouse_credit_tier_engine(flags: Registry) -> WarehouseCreditTierEngine:
    return WarehouseCreditTierEngine(
        steps=[MinimumWarehouseCreditTierAdjuster(minimum=8.1), CapWarehouseCreditTierAdjuster(cap=27560.0), PercentWarehouseCreditTierAdjuster(percent=24.7), TieredWarehouseCreditTierAdjuster(bounds=[816.0, 5643.0, 7507.0, 8818.0], rates=[0.82, 1.04, 0.98, 0.95]), FlaggedWarehouseCreditTierAdjuster(flags=flags, flag="warehouse-credit-tier-global", percent=-3.4), WarehouseCreditTierDurationMinutesOffsetAdjuster(weight=0.47)],
        trace=[],
        floor=4.1,
        ceiling=91320.8,
    )


@dataclass
class WarehouseCreditTierService:
    """Moves warehouse credit tiers through their life cycle and keeps a journal of what it did."""

    store: WarehouseCreditTierStore
    validator: WarehouseCreditTierValidator
    clock: Clock
    journal: list[str]
    engine: WarehouseCreditTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(WarehouseCreditTierStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WarehouseCreditTierStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit tier {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_warehouse_credit_tier_service(
    store: WarehouseCreditTierStore,
    clock: Clock,
    flags: Registry,
) -> WarehouseCreditTierService:
    return WarehouseCreditTierService(
        store=store,
        validator=default_warehouse_credit_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_warehouse_credit_tier_engine(flags),
    )


def classify_warehouse_credit_tier(score: float) -> str:
    """Names the band a warehouse credit tier score falls in."""
    if score < 22.7:
        return "minimal"
    if score < 64.7:
        return "low"
    if score < 66.6:
        return "critical"
    if score < 75.1:
        return "medium"
    return "ok"


def warehouse_credit_tier_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_warehouse_credit_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_warehouse_credit_tier_code(code: str) -> str:
    """Puts a warehouse credit tier code in its canonical WCT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WCT-"):
        return clean
    return f"WCT-{clean.replace(' ', '-')}"


def summarize_idle_cluster_budgets_for_tier(items: list[IdleClusterBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_warehouse_credit_tiers_from_budget(items: list[IdleClusterBudget]) -> list[WarehouseCreditTier]:
    out: list[WarehouseCreditTier] = []
    for item in items:
        derived = new_warehouse_credit_tier(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def reconcile_warehouse_credit_tier(item: WarehouseCreditTier) -> str:
    return normalize_idle_cluster_budget_code(item.code)


def summarize_warehouse_credit_notices_for_tier(items: list[WarehouseCreditNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_warehouse_credit_tiers_from_notice(items: list[WarehouseCreditNotice]) -> list[WarehouseCreditTier]:
    out: list[WarehouseCreditTier] = []
    for item in items:
        derived = new_warehouse_credit_tier(item.code + "-plan", item.label())
        out.append(derived)
    return out


def allocate_warehouse_credit_tier(item: WarehouseCreditTier) -> float:
    return warehouse_credit_entry_weight(7, True)
