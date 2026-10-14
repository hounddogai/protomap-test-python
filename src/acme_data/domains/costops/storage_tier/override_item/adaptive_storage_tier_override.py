"""Adaptive storage tier overrides: the record, its validation rules, stores, calculation, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.batch.fallback_warehouse_credit_batch import (
    FallbackWarehouseCreditBatch,
)
from acme_data.domains.costops.warehouse_credit.batch.global_warehouse_credit_budget import (
    global_warehouse_credit_budget_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveStorageTierOverrideStatus(StrEnum):
    """Where a adaptive storage tier override is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AdaptiveStorageTierOverride:
    """A adaptive storage tier override. Its code is unique within a tenant."""

    code: str
    name: str
    source: str
    ends_at: int
    priority: int
    archived: bool
    owner_id: str
    floor_value: float
    version: int
    discount: float
    watermark: int
    status: AdaptiveStorageTierOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveStorageTierOverrideStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveStorageTierOverrideStatus) -> bool:
        match self.status:
            case AdaptiveStorageTierOverrideStatus.IDLE:
                return next_ == AdaptiveStorageTierOverrideStatus.STOPPED
            case AdaptiveStorageTierOverrideStatus.WARMING:
                return next_ == AdaptiveStorageTierOverrideStatus.READY or next_ == AdaptiveStorageTierOverrideStatus.STOPPED
            case AdaptiveStorageTierOverrideStatus.READY:
                match next_:
                    case AdaptiveStorageTierOverrideStatus.DRAINING | AdaptiveStorageTierOverrideStatus.STOPPED:
                        return True
                return False
            case AdaptiveStorageTierOverrideStatus.DRAINING:
                return next_ == AdaptiveStorageTierOverrideStatus.STOPPED
        return False

    def move_to(self, next_: AdaptiveStorageTierOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive storage tier override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{'adaptive storage tier override'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.version) * self.floor_value, 2)

    def copy(self) -> AdaptiveStorageTierOverride:
        return AdaptiveStorageTierOverride(
            code=self.code,
            name=self.name,
            source=self.source,
            ends_at=self.ends_at,
            priority=self.priority,
            archived=self.archived,
            owner_id=self.owner_id,
            floor_value=self.floor_value,
            version=self.version,
            discount=self.discount,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_adaptive_storage_tier_override(code: str, name: str) -> AdaptiveStorageTierOverride:
    """Starts a adaptive storage tier override in status idle."""
    return AdaptiveStorageTierOverride(
        code=code,
        name=name,
        source="",
        ends_at=0,
        priority=0,
        archived=False,
        owner_id="",
        floor_value=0.0,
        version=0,
        discount=0.0,
        watermark=0,
        status=AdaptiveStorageTierOverrideStatus.IDLE,
    )


class AdaptiveStorageTierOverrideRule(Protocol):
    """A rule a adaptive storage tier override must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveStorageTierOverride) -> list[str]: ...


@dataclass
class AdaptiveStorageTierOverrideCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveStorageTierOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveStorageTierOverrideRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveStorageTierOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveStorageTierOverrideFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveStorageTierOverride) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveStorageTierOverrideCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveStorageTierOverride) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveStorageTierOverrideValidator:
    """Runs every rule of a adaptive storage tier override."""

    rules: list[AdaptiveStorageTierOverrideRule]

    def validate(self, item: AdaptiveStorageTierOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveStorageTierOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveStorageTierOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_storage_tier_override_validator() -> AdaptiveStorageTierOverrideValidator:
    return AdaptiveStorageTierOverrideValidator(
        rules=[AdaptiveStorageTierOverrideCodeLengthRule(max_length=64), AdaptiveStorageTierOverrideRequiredCodeRule(message="adaptive storage tier override needs a value"), AdaptiveStorageTierOverrideFloorValueRangeRule(min=0.7, max=1981.7), AdaptiveStorageTierOverrideCodePrefixRule(prefix="X")],
    )


class AdaptiveStorageTierOverrideStore(Protocol):
    """Keeps adaptive storage tier overrides by code."""

    def find(self, code: str) -> AdaptiveStorageTierOverride | None: ...

    def save(self, item: AdaptiveStorageTierOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveStorageTierOverride]: ...


@dataclass
class MemoryAdaptiveStorageTierOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveStorageTierOverride]
    order: list[str]

    def find(self, code: str) -> AdaptiveStorageTierOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveStorageTierOverride) -> None:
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

    def list(self) -> list[AdaptiveStorageTierOverride]:
        out: list[AdaptiveStorageTierOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_storage_tier_override_store() -> AdaptiveStorageTierOverrideStore:
    return MemoryAdaptiveStorageTierOverrideStore(items={}, order=[])


@dataclass
class CachedAdaptiveStorageTierOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveStorageTierOverrideStore
    entries: dict[str, AdaptiveStorageTierOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveStorageTierOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveStorageTierOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveStorageTierOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveStorageTierOverride]:
        return self.inner.list()


def new_cached_adaptive_storage_tier_override_store(
    inner: MemoryAdaptiveStorageTierOverrideStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveStorageTierOverrideStore:
    return CachedAdaptiveStorageTierOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveStorageTierOverrideQuery:
    """Selects adaptive storage tier overrides. Empty fields match all."""

    source: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveStorageTierOverride) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveStorageTierOverride]) -> list[AdaptiveStorageTierOverride]:
        matched: list[AdaptiveStorageTierOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_storage_tier_overrides(
    store: AdaptiveStorageTierOverrideStore,
    query: AdaptiveStorageTierOverrideQuery,
) -> list[AdaptiveStorageTierOverride]:
    return query.apply(store.list())


class AdaptiveStorageTierOverrideStep(Protocol):
    """One step of the adaptive storage tier override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveStorageTierOverride, value: float) -> float: ...


@dataclass
class CapAdaptiveStorageTierOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveStorageTierOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumAdaptiveStorageTierOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveStorageTierOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentAdaptiveStorageTierOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveStorageTierOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveStorageTierOverrideEngine:
    """Runs the adaptive storage tier override steps in order and keeps a trace of each."""

    steps: list[AdaptiveStorageTierOverrideStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveStorageTierOverride) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveStorageTierOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_storage_tier_override_engine() -> AdaptiveStorageTierOverrideEngine:
    return AdaptiveStorageTierOverrideEngine(
        steps=[CapAdaptiveStorageTierOverrideAdjuster(cap=30651.0), MinimumAdaptiveStorageTierOverrideAdjuster(minimum=29.5), PercentAdaptiveStorageTierOverrideAdjuster(percent=6.2)],
        trace=[],
        floor=2.8,
        ceiling=53398.2,
    )


@dataclass
class AdaptiveStorageTierOverrideReport:
    """Totals of adaptive storage tier overrides by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_adaptive_storage_tier_override_report(
    title: str,
    items: list[AdaptiveStorageTierOverride],
    clock: Clock,
) -> AdaptiveStorageTierOverrideReport:
    groups: dict[str, list[AdaptiveStorageTierOverride]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveStorageTierOverride] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return AdaptiveStorageTierOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveStorageTierOverrideCoordinator:
    """Moves adaptive storage tier overrides through their life cycle and keeps a journal of what it did."""

    store: AdaptiveStorageTierOverrideStore
    validator: AdaptiveStorageTierOverrideValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveStorageTierOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive storage tier override {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveStorageTierOverrideStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive storage tier override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveStorageTierOverrideStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive storage tier override {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_adaptive_storage_tier_override_coordinator(
    store: AdaptiveStorageTierOverrideStore,
    clock: Clock,
) -> AdaptiveStorageTierOverrideCoordinator:
    return AdaptiveStorageTierOverrideCoordinator(
        store=store,
        validator=default_adaptive_storage_tier_override_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_storage_tier_override_engine(),
    )


def classify_adaptive_storage_tier_override(score: float) -> str:
    """Names the band a adaptive storage tier override score falls in."""
    if score < 23.8:
        return "ok"
    if score < 34.3:
        return "medium"
    if score < 91.1:
        return "high"
    return "minimal"


def adaptive_storage_tier_override_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_fallback_warehouse_credit_batches_for_override(
    items: list[FallbackWarehouseCreditBatch],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_adaptive_storage_tier_overrides_from_batch(
    items: list[FallbackWarehouseCreditBatch],
) -> list[AdaptiveStorageTierOverride]:
    out: list[AdaptiveStorageTierOverride] = []
    for item in items:
        derived = new_adaptive_storage_tier_override(item.code + "-draft", item.label())
        out.append(derived)
    return out


def match_adaptive_storage_tier_override(item: AdaptiveStorageTierOverride) -> str:
    return global_warehouse_credit_budget_bucket(item.weighted_value())
