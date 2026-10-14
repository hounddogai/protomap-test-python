"""Fallback storage tier groups: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.proposal.manual_warehouse_credit_exception import (
    ManualWarehouseCreditException,
)
from acme_data.domains.costops.warehouse_credit.proposal.tiered_warehouse_credit_estimate import (
    tiered_warehouse_credit_estimate_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class FallbackStorageTierGroupStatus(StrEnum):
    """Where a fallback storage tier group is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class FallbackStorageTierGroup:
    """One fallback storage tier group, with what the planners need to act on it."""

    code: str
    label: str
    source: str
    limit: int
    rate: float
    status: FallbackStorageTierGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackStorageTierGroupStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: FallbackStorageTierGroupStatus) -> bool:
        match self.status:
            case FallbackStorageTierGroupStatus.IDLE:
                return next_ == FallbackStorageTierGroupStatus.WARMING or next_ == FallbackStorageTierGroupStatus.READY
            case FallbackStorageTierGroupStatus.WARMING:
                return next_ == FallbackStorageTierGroupStatus.READY
            case FallbackStorageTierGroupStatus.READY:
                match next_:
                    case FallbackStorageTierGroupStatus.DRAINING:
                        return True
                return False
            case FallbackStorageTierGroupStatus.DRAINING:
                return next_ == FallbackStorageTierGroupStatus.STOPPED
        return False

    def move_to(self, next_: FallbackStorageTierGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback storage tier group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_value(self) -> float:
        return round(self.rate * float(self.limit), 2)

    def copy(self) -> FallbackStorageTierGroup:
        return FallbackStorageTierGroup(
            code=self.code,
            label=self.label,
            source=self.source,
            limit=self.limit,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_fallback_storage_tier_group(code: str, label: str) -> FallbackStorageTierGroup:
    """Starts a fallback storage tier group in status idle."""
    return FallbackStorageTierGroup(
        code=code,
        label=label,
        source="",
        limit=0,
        rate=0.0,
        status=FallbackStorageTierGroupStatus.IDLE,
    )


class FallbackStorageTierGroupRule(Protocol):
    """A rule a fallback storage tier group must pass. Check returns its problems, or none."""

    def check(self, item: FallbackStorageTierGroup) -> list[str]: ...


@dataclass
class FallbackStorageTierGroupRateRangeRule:
    min: float
    max: float

    def check(self, item: FallbackStorageTierGroup) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class FallbackStorageTierGroupLimitRangeRule:
    min: int
    max: int

    def check(self, item: FallbackStorageTierGroup) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackStorageTierGroupRequiredLabelRule:
    message: str

    def check(self, item: FallbackStorageTierGroup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackStorageTierGroupCodeLengthRule:
    max_length: int

    def check(self, item: FallbackStorageTierGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackStorageTierGroupRequiredCodeRule:
    message: str

    def check(self, item: FallbackStorageTierGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackStorageTierGroupSourceLengthRule:
    max_length: int

    def check(self, item: FallbackStorageTierGroup) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackStorageTierGroupValidator:
    """Runs every rule of a fallback storage tier group."""

    rules: list[FallbackStorageTierGroupRule]

    def validate(self, item: FallbackStorageTierGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackStorageTierGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackStorageTierGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_storage_tier_group_validator() -> FallbackStorageTierGroupValidator:
    return FallbackStorageTierGroupValidator(
        rules=[FallbackStorageTierGroupRateRangeRule(min=0.3, max=1830.1), FallbackStorageTierGroupLimitRangeRule(min=64, max=3600), FallbackStorageTierGroupRequiredLabelRule(message="fallback storage tier group needs this field"), FallbackStorageTierGroupCodeLengthRule(max_length=1000), FallbackStorageTierGroupRequiredCodeRule(message="fallback storage tier group needs a value"), FallbackStorageTierGroupSourceLengthRule(max_length=86400)],
    )


class FallbackStorageTierGroupStore(Protocol):
    """Keeps fallback storage tier groups by code."""

    def find(self, code: str) -> FallbackStorageTierGroup | None: ...

    def save(self, item: FallbackStorageTierGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackStorageTierGroup]: ...


@dataclass
class MemoryFallbackStorageTierGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackStorageTierGroup]
    order: list[str]

    def find(self, code: str) -> FallbackStorageTierGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackStorageTierGroup) -> None:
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

    def list(self) -> list[FallbackStorageTierGroup]:
        out: list[FallbackStorageTierGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_storage_tier_group_store() -> FallbackStorageTierGroupStore:
    return MemoryFallbackStorageTierGroupStore(items={}, order=[])


@dataclass
class CachedFallbackStorageTierGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackStorageTierGroupStore
    entries: dict[str, FallbackStorageTierGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackStorageTierGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackStorageTierGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackStorageTierGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackStorageTierGroup]:
        return self.inner.list()


def new_cached_fallback_storage_tier_group_store(
    inner: MemoryFallbackStorageTierGroupStore,
    ttl: int,
    clock: Clock,
) -> FallbackStorageTierGroupStore:
    return CachedFallbackStorageTierGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackStorageTierGroupQuery:
    """Selects fallback storage tier groups. Empty fields match all."""

    source: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackStorageTierGroup) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackStorageTierGroup]) -> list[FallbackStorageTierGroup]:
        matched: list[FallbackStorageTierGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_storage_tier_groups(
    store: FallbackStorageTierGroupStore,
    query: FallbackStorageTierGroupQuery,
) -> list[FallbackStorageTierGroup]:
    return query.apply(store.list())


class FallbackStorageTierGroupAdjuster(Protocol):
    """One step of the fallback storage tier group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackStorageTierGroup, value: float) -> float: ...


@dataclass
class RoundingFallbackStorageTierGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackStorageTierGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredFallbackStorageTierGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackStorageTierGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FallbackStorageTierGroupRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: FallbackStorageTierGroup, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class MinimumFallbackStorageTierGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackStorageTierGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SourceFallbackStorageTierGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: FallbackStorageTierGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FallbackStorageTierGroupEngine:
    """Runs the fallback storage tier group steps in order and keeps a trace of each."""

    steps: list[FallbackStorageTierGroupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackStorageTierGroup) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[FallbackStorageTierGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_storage_tier_group_engine() -> FallbackStorageTierGroupEngine:
    return FallbackStorageTierGroupEngine(
        steps=[RoundingFallbackStorageTierGroupAdjuster(step=1.0), TieredFallbackStorageTierGroupAdjuster(bounds=[199.0, 2333.0, 3620.0], rates=[1.16, 1.03, 1.01]), FallbackStorageTierGroupRateOffsetAdjuster(weight=1.37), MinimumFallbackStorageTierGroupAdjuster(minimum=28.7), SourceFallbackStorageTierGroupAdjuster(factors={"central": 1.3, "south": 0.84})],
        trace=[],
        floor=4.1,
        ceiling=34124.6,
    )


@dataclass
class FallbackStorageTierGroupView:
    """How screens and exports show a fallback storage tier group."""

    code_text: str
    label: str
    source: str
    limit: str
    rate: str
    status_label: str


def to_fallback_storage_tier_group_view(item: FallbackStorageTierGroup) -> FallbackStorageTierGroupView:
    return FallbackStorageTierGroupView(
        code_text=item.code,
        label=item.label,
        source=item.source,
        limit=str(item.limit),
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_storage_tier_group_views(
    items: list[FallbackStorageTierGroup],
) -> list[FallbackStorageTierGroupView]:
    views: list[FallbackStorageTierGroupView] = []
    for item in items:
        views.append(to_fallback_storage_tier_group_view(item))
    return views


def sum_fallback_storage_tier_group_view(view: FallbackStorageTierGroupView) -> float:
    parsed_limit = int(view.limit)
    parsed_rate = float(view.rate)
    return float(parsed_limit) + parsed_rate


@dataclass
class FallbackStorageTierGroupWorkflow:
    """Moves fallback storage tier groups through their life cycle and keeps a journal of what it did."""

    store: FallbackStorageTierGroupStore
    validator: FallbackStorageTierGroupValidator
    clock: Clock
    journal: list[str]
    engine: FallbackStorageTierGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback storage tier group {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackStorageTierGroupStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback storage tier group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackStorageTierGroupStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback storage tier group {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_fallback_storage_tier_group_workflow(
    store: FallbackStorageTierGroupStore,
    clock: Clock,
) -> FallbackStorageTierGroupWorkflow:
    return FallbackStorageTierGroupWorkflow(
        store=store,
        validator=default_fallback_storage_tier_group_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_storage_tier_group_engine(),
    )


def fallback_storage_tier_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 84822.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 84822.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_fallback_storage_tier_group_code(code: str) -> str:
    """Puts a fallback storage tier group code in its canonical FSTG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FSTG-"):
        return clean
    return f"FSTG-{clean.replace(' ', '-')}"


def fallback_storage_tier_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def summarize_manual_warehouse_credit_exceptions_for_group(
    items: list[ManualWarehouseCreditException],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_fallback_storage_tier_groups_from_exception(
    items: list[ManualWarehouseCreditException],
) -> list[FallbackStorageTierGroup]:
    out: list[FallbackStorageTierGroup] = []
    for item in items:
        derived = new_fallback_storage_tier_group(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def resolve_fallback_storage_tier_group(item: FallbackStorageTierGroup) -> float:
    return tiered_warehouse_credit_estimate_weight(3, True)
