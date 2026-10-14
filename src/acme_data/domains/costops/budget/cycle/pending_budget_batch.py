"""Pending budget batches: the record, its validation rules, stores, calculation, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.storage_tier.tier_template.regional_storage_tier_quota import (
    RegionalStorageTierQuota,
    normalize_regional_storage_tier_quota_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingBudgetBatchStatus(StrEnum):
    """Where a pending budget batch is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PendingBudgetBatch:
    """A pending budget batch as the budget team keeps it."""

    code: str
    title: str
    country: str
    currency: str
    threshold: float
    attempts: int
    starts_at: int
    sample_rate: float
    capacity: int
    status: PendingBudgetBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingBudgetBatchStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PendingBudgetBatchStatus) -> bool:
        match self.status:
            case PendingBudgetBatchStatus.NEW:
                match next_:
                    case PendingBudgetBatchStatus.QUEUED | PendingBudgetBatchStatus.DONE:
                        return True
                return False
            case PendingBudgetBatchStatus.QUEUED:
                match next_:
                    case PendingBudgetBatchStatus.FAILED:
                        return True
                return False
            case PendingBudgetBatchStatus.RUNNING:
                return next_ == PendingBudgetBatchStatus.FAILED
            case PendingBudgetBatchStatus.DONE:
                return next_ == PendingBudgetBatchStatus.FAILED
        return False

    def move_to(self, next_: PendingBudgetBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending budget batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_value(self) -> float:
        return round(float(self.starts_at) - float(self.attempts), 2)

    def copy(self) -> PendingBudgetBatch:
        return PendingBudgetBatch(
            code=self.code,
            title=self.title,
            country=self.country,
            currency=self.currency,
            threshold=self.threshold,
            attempts=self.attempts,
            starts_at=self.starts_at,
            sample_rate=self.sample_rate,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_pending_budget_batch(code: str, title: str) -> PendingBudgetBatch:
    """Starts a pending budget batch in status new."""
    return PendingBudgetBatch(
        code=code,
        title=title,
        country="",
        currency="",
        threshold=0.0,
        attempts=0,
        starts_at=0,
        sample_rate=0.0,
        capacity=0,
        status=PendingBudgetBatchStatus.NEW,
    )


class PendingBudgetBatchRule(Protocol):
    """A rule a pending budget batch must pass. Check returns its problems, or none."""

    def check(self, item: PendingBudgetBatch) -> list[str]: ...


@dataclass
class PendingBudgetBatchAllowedCountryRule:
    allowed: list[str]

    def check(self, item: PendingBudgetBatch) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.country) in self.allowed:
            return [f"country {item.country} is missing"]
        return []


@dataclass
class PendingBudgetBatchTitleLengthRule:
    max_length: int

    def check(self, item: PendingBudgetBatch) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingBudgetBatchCodePrefixRule:
    prefix: str

    def check(self, item: PendingBudgetBatch) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingBudgetBatchRequiredCodeRule:
    message: str

    def check(self, item: PendingBudgetBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingBudgetBatchThresholdRangeRule:
    min: float
    max: float

    def check(self, item: PendingBudgetBatch) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class PendingBudgetBatchValidator:
    """Runs every rule of a pending budget batch."""

    rules: list[PendingBudgetBatchRule]

    def validate(self, item: PendingBudgetBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingBudgetBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingBudgetBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_budget_batch_validator() -> PendingBudgetBatchValidator:
    return PendingBudgetBatchValidator(
        rules=[PendingBudgetBatchAllowedCountryRule(allowed=["adaptive"]), PendingBudgetBatchTitleLengthRule(max_length=86400), PendingBudgetBatchCodePrefixRule(prefix="X"), PendingBudgetBatchRequiredCodeRule(message="pending budget batch needs this field"), PendingBudgetBatchThresholdRangeRule(min=8.1, max=2136.3)],
    )


class PendingBudgetBatchStore(Protocol):
    """Keeps pending budget batches by code."""

    def find(self, code: str) -> PendingBudgetBatch | None: ...

    def save(self, item: PendingBudgetBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingBudgetBatch]: ...


@dataclass
class MemoryPendingBudgetBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingBudgetBatch]
    order: list[str]

    def find(self, code: str) -> PendingBudgetBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingBudgetBatch) -> None:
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

    def list(self) -> list[PendingBudgetBatch]:
        out: list[PendingBudgetBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_budget_batch_store() -> PendingBudgetBatchStore:
    return MemoryPendingBudgetBatchStore(items={}, order=[])


@dataclass
class CachedPendingBudgetBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingBudgetBatchStore
    entries: dict[str, PendingBudgetBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingBudgetBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingBudgetBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingBudgetBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingBudgetBatch]:
        return self.inner.list()


def new_cached_pending_budget_batch_store(
    inner: MemoryPendingBudgetBatchStore,
    ttl: int,
    clock: Clock,
) -> PendingBudgetBatchStore:
    return CachedPendingBudgetBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingBudgetBatchQuery:
    """Selects pending budget batches. Empty fields match all."""

    country: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingBudgetBatch) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingBudgetBatch]) -> list[PendingBudgetBatch]:
        matched: list[PendingBudgetBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_budget_batches(
    store: PendingBudgetBatchStore,
    query: PendingBudgetBatchQuery,
) -> list[PendingBudgetBatch]:
    return query.apply(store.list())


class PendingBudgetBatchAdjuster(Protocol):
    """One step of the pending budget batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingBudgetBatch, value: float) -> float: ...


@dataclass
class MinimumPendingBudgetBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingBudgetBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CountryPendingBudgetBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: PendingBudgetBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentPendingBudgetBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingBudgetBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingBudgetBatchEngine:
    """Runs the pending budget batch steps in order and keeps a trace of each."""

    steps: list[PendingBudgetBatchAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingBudgetBatch) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[PendingBudgetBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_budget_batch_engine() -> PendingBudgetBatchEngine:
    return PendingBudgetBatchEngine(
        steps=[MinimumPendingBudgetBatchAdjuster(minimum=7.7), CountryPendingBudgetBatchAdjuster(factors={"online": 0.96, "east": 0.81}), PercentPendingBudgetBatchAdjuster(percent=-4.2)],
        trace=[],
        floor=2.2,
        ceiling=57806.1,
    )


@dataclass
class PendingBudgetBatchReport:
    """Totals of pending budget batches by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_pending_budget_batch_report(
    title: str,
    items: list[PendingBudgetBatch],
    clock: Clock,
) -> PendingBudgetBatchReport:
    groups: dict[str, list[PendingBudgetBatch]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingBudgetBatch] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return PendingBudgetBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingBudgetBatchManager:
    """Moves pending budget batches through their life cycle and keeps a journal of what it did."""

    store: PendingBudgetBatchStore
    validator: PendingBudgetBatchValidator
    clock: Clock
    journal: list[str]
    engine: PendingBudgetBatchEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending budget batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingBudgetBatchStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending budget batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingBudgetBatchStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending budget batch {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_pending_budget_batch_manager(store: PendingBudgetBatchStore, clock: Clock) -> PendingBudgetBatchManager:
    return PendingBudgetBatchManager(
        store=store,
        validator=default_pending_budget_batch_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_budget_batch_engine(),
    )


def pending_budget_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.56
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def pending_budget_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def pending_budget_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 31073.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 31073.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_regional_storage_tier_quotas_for_batch(items: list[RegionalStorageTierQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_pending_budget_batches_from_quota(items: list[RegionalStorageTierQuota]) -> list[PendingBudgetBatch]:
    out: list[PendingBudgetBatch] = []
    for item in items:
        derived = new_pending_budget_batch(item.code + "-draft", item.label())
        out.append(derived)
    return out


def derive_pending_budget_batch(item: PendingBudgetBatch) -> str:
    return normalize_regional_storage_tier_quota_code(item.code)
