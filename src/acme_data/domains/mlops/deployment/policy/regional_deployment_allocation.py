"""Regional deployment allocations: the record, its validation rules, stores, calculation, views, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.rollup.tiered_deployment_rollup import (
    TieredDeploymentRollup,
    tiered_deployment_rollup_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class RegionalDeploymentAllocationStatus(StrEnum):
    """Where a regional deployment allocation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RegionalDeploymentAllocation:
    """The record of a regional deployment allocation and its current status."""

    code: str
    title: str
    feature_name: str
    weight: float
    approved: bool
    ends_at: int
    active: bool
    bytes_scanned: int
    locale: str
    status: RegionalDeploymentAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalDeploymentAllocationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RegionalDeploymentAllocationStatus) -> bool:
        match self.status:
            case RegionalDeploymentAllocationStatus.PLANNED:
                return next_ == RegionalDeploymentAllocationStatus.COMPLETED or next_ == RegionalDeploymentAllocationStatus.CANCELLED
            case RegionalDeploymentAllocationStatus.SCHEDULED:
                match next_:
                    case RegionalDeploymentAllocationStatus.IN_PROGRESS | RegionalDeploymentAllocationStatus.COMPLETED:
                        return True
                return False
            case RegionalDeploymentAllocationStatus.IN_PROGRESS:
                return next_ == RegionalDeploymentAllocationStatus.COMPLETED
            case RegionalDeploymentAllocationStatus.COMPLETED:
                match next_:
                    case RegionalDeploymentAllocationStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalDeploymentAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional deployment allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'regional deployment allocation'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.bytes_scanned) + self.weight, 2)

    def copy(self) -> RegionalDeploymentAllocation:
        return RegionalDeploymentAllocation(
            code=self.code,
            title=self.title,
            feature_name=self.feature_name,
            weight=self.weight,
            approved=self.approved,
            ends_at=self.ends_at,
            active=self.active,
            bytes_scanned=self.bytes_scanned,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_regional_deployment_allocation(code: str, title: str) -> RegionalDeploymentAllocation:
    """Starts a regional deployment allocation in status planned."""
    return RegionalDeploymentAllocation(
        code=code,
        title=title,
        feature_name="",
        weight=0.0,
        approved=False,
        ends_at=0,
        active=False,
        bytes_scanned=0,
        locale="",
        status=RegionalDeploymentAllocationStatus.PLANNED,
    )


class RegionalDeploymentAllocationRule(Protocol):
    """A rule a regional deployment allocation must pass. Check returns its problems, or none."""

    def check(self, item: RegionalDeploymentAllocation) -> list[str]: ...


@dataclass
class RegionalDeploymentAllocationApprovedGuardRule:
    limit: float

    def check(self, item: RegionalDeploymentAllocation) -> list[str]:
        if item.approved and item.weight > self.limit:
            return [f"weight {item.weight} exceeds {self.limit} while approved"]
        return []


@dataclass
class RegionalDeploymentAllocationRequiredLocaleRule:
    message: str

    def check(self, item: RegionalDeploymentAllocation) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalDeploymentAllocationAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RegionalDeploymentAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class RegionalDeploymentAllocationFeatureNameLengthRule:
    max_length: int

    def check(self, item: RegionalDeploymentAllocation) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalDeploymentAllocationWeightRangeRule:
    min: float
    max: float

    def check(self, item: RegionalDeploymentAllocation) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalDeploymentAllocationBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: RegionalDeploymentAllocation) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalDeploymentAllocationValidator:
    """Runs every rule of a regional deployment allocation."""

    rules: list[RegionalDeploymentAllocationRule]

    def validate(self, item: RegionalDeploymentAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalDeploymentAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalDeploymentAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_deployment_allocation_validator() -> RegionalDeploymentAllocationValidator:
    return RegionalDeploymentAllocationValidator(
        rules=[RegionalDeploymentAllocationApprovedGuardRule(limit=5.2), RegionalDeploymentAllocationRequiredLocaleRule(message="regional deployment allocation needs this field"), RegionalDeploymentAllocationAllowedCodeRule(allowed=["seasonal"]), RegionalDeploymentAllocationFeatureNameLengthRule(max_length=86400), RegionalDeploymentAllocationWeightRangeRule(min=5.4, max=1688.9), RegionalDeploymentAllocationBytesScannedRangeRule(min=16, max=1000)],
    )


class RegionalDeploymentAllocationStore(Protocol):
    """Keeps regional deployment allocations by code."""

    def find(self, code: str) -> RegionalDeploymentAllocation | None: ...

    def save(self, item: RegionalDeploymentAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalDeploymentAllocation]: ...


@dataclass
class MemoryRegionalDeploymentAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalDeploymentAllocation]
    order: list[str]

    def find(self, code: str) -> RegionalDeploymentAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalDeploymentAllocation) -> None:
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

    def list(self) -> list[RegionalDeploymentAllocation]:
        out: list[RegionalDeploymentAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_deployment_allocation_store() -> RegionalDeploymentAllocationStore:
    return MemoryRegionalDeploymentAllocationStore(items={}, order=[])


@dataclass
class CachedRegionalDeploymentAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalDeploymentAllocationStore
    entries: dict[str, RegionalDeploymentAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalDeploymentAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalDeploymentAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalDeploymentAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalDeploymentAllocation]:
        return self.inner.list()


def new_cached_regional_deployment_allocation_store(
    inner: MemoryRegionalDeploymentAllocationStore,
    ttl: int,
    clock: Clock,
) -> RegionalDeploymentAllocationStore:
    return CachedRegionalDeploymentAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalDeploymentAllocationQuery:
    """Selects regional deployment allocations. Empty fields match all."""

    locale: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalDeploymentAllocation) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalDeploymentAllocation]) -> list[RegionalDeploymentAllocation]:
        matched: list[RegionalDeploymentAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_deployment_allocations(
    store: RegionalDeploymentAllocationStore,
    query: RegionalDeploymentAllocationQuery,
) -> list[RegionalDeploymentAllocation]:
    return query.apply(store.list())


class RegionalDeploymentAllocationAdjuster(Protocol):
    """One step of the regional deployment allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalDeploymentAllocation, value: float) -> float: ...


@dataclass
class RegionalDeploymentAllocationBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: RegionalDeploymentAllocation, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class MinimumRegionalDeploymentAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalDeploymentAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredRegionalDeploymentAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalDeploymentAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingRegionalDeploymentAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalDeploymentAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentRegionalDeploymentAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalDeploymentAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LocaleRegionalDeploymentAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: RegionalDeploymentAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RegionalDeploymentAllocationEngine:
    """Runs the regional deployment allocation steps in order and keeps a trace of each."""

    steps: list[RegionalDeploymentAllocationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalDeploymentAllocation) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[RegionalDeploymentAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_deployment_allocation_engine() -> RegionalDeploymentAllocationEngine:
    return RegionalDeploymentAllocationEngine(
        steps=[RegionalDeploymentAllocationBytesScannedOffsetAdjuster(weight=1.36), MinimumRegionalDeploymentAllocationAdjuster(minimum=33.4), TieredRegionalDeploymentAllocationAdjuster(bounds=[1021.0, 3122.0, 4183.0], rates=[1.14, 1.02, 1.01]), RoundingRegionalDeploymentAllocationAdjuster(step=0.05), PercentRegionalDeploymentAllocationAdjuster(percent=-3.6), LocaleRegionalDeploymentAllocationAdjuster(factors={"west": 1.33, "north": 0.74})],
        trace=[],
        floor=0.4,
        ceiling=95088.7,
    )


@dataclass
class RegionalDeploymentAllocationView:
    """How screens and exports show a regional deployment allocation."""

    code_text: str
    title: str
    feature_name: str
    weight: str
    approved_text: str
    ends_at_text: str
    active_text: str
    bytes_scanned_text: str
    locale_text: str
    status_label: str


def to_regional_deployment_allocation_view(item: RegionalDeploymentAllocation) -> RegionalDeploymentAllocationView:
    return RegionalDeploymentAllocationView(
        code_text=item.code,
        title=item.title,
        feature_name=truncate(item.feature_name, 40),
        weight=format(item.weight, ".2f"),
        approved_text=f"{item.approved}",
        ends_at_text=str(item.ends_at),
        active_text=f"{item.active}",
        bytes_scanned_text=str(item.bytes_scanned),
        locale_text=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_regional_deployment_allocation_views(
    items: list[RegionalDeploymentAllocation],
) -> list[RegionalDeploymentAllocationView]:
    views: list[RegionalDeploymentAllocationView] = []
    for item in items:
        views.append(to_regional_deployment_allocation_view(item))
    return views


def sum_regional_deployment_allocation_view(view: RegionalDeploymentAllocationView) -> float:
    parsed_weight = float(view.weight)
    parsed_ends_at = int(view.ends_at_text)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    return parsed_weight + float(parsed_ends_at) + float(parsed_bytes_scanned)


@dataclass
class RegionalDeploymentAllocationWorkflow:
    """Moves regional deployment allocations through their life cycle and keeps a journal of what it did."""

    store: RegionalDeploymentAllocationStore
    validator: RegionalDeploymentAllocationValidator
    clock: Clock
    journal: list[str]
    engine: RegionalDeploymentAllocationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional deployment allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalDeploymentAllocationStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional deployment allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalDeploymentAllocationStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional deployment allocation {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_regional_deployment_allocation_workflow(
    store: RegionalDeploymentAllocationStore,
    clock: Clock,
) -> RegionalDeploymentAllocationWorkflow:
    return RegionalDeploymentAllocationWorkflow(
        store=store,
        validator=default_regional_deployment_allocation_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_deployment_allocation_engine(),
    )


def merge_regional_deployment_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def regional_deployment_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.69
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_regional_deployment_allocation(score: float) -> str:
    """Names the band a regional deployment allocation score falls in."""
    if score < 7.3:
        return "medium"
    if score < 9.7:
        return "critical"
    if score < 53.4:
        return "high"
    return "minimal"


def summarize_tiered_deployment_rollups_for_allocation(items: list[TieredDeploymentRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_regional_deployment_allocations_from_rollup(
    items: list[TieredDeploymentRollup],
) -> list[RegionalDeploymentAllocation]:
    out: list[RegionalDeploymentAllocation] = []
    for item in items:
        derived = new_regional_deployment_allocation(item.code + "-copy", item.label())
        out.append(derived)
    return out


def compute_regional_deployment_allocation(item: RegionalDeploymentAllocation) -> str:
    return tiered_deployment_rollup_bucket(item.weighted_exposure())
