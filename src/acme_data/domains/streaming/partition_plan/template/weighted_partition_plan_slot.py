"""Weighted partition plan slots: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedPartitionPlanSlotStatus(StrEnum):
    """Where a weighted partition plan slot is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WeightedPartitionPlanSlot:
    """A weighted partition plan slot as the partition plan team keeps it."""

    code: str
    name: str
    unit: str
    rate: float
    approved: bool
    schema_version: int
    updated_at: int
    status: WeightedPartitionPlanSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedPartitionPlanSlotStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedPartitionPlanSlotStatus) -> bool:
        match self.status:
            case WeightedPartitionPlanSlotStatus.REQUESTED:
                match next_:
                    case WeightedPartitionPlanSlotStatus.EXPIRED:
                        return True
                return False
            case WeightedPartitionPlanSlotStatus.GRANTED:
                match next_:
                    case WeightedPartitionPlanSlotStatus.REVOKED | WeightedPartitionPlanSlotStatus.EXPIRED:
                        return True
                return False
            case WeightedPartitionPlanSlotStatus.REVOKED:
                return next_ == WeightedPartitionPlanSlotStatus.EXPIRED
        return False

    def move_to(self, next_: WeightedPartitionPlanSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted partition plan slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{'weighted partition plan slot'} {self.code}"

    def weighted_total(self) -> float:
        return round(float(self.updated_at) - float(self.schema_version), 2)

    def copy(self) -> WeightedPartitionPlanSlot:
        return WeightedPartitionPlanSlot(
            code=self.code,
            name=self.name,
            unit=self.unit,
            rate=self.rate,
            approved=self.approved,
            schema_version=self.schema_version,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_weighted_partition_plan_slot(code: str, name: str) -> WeightedPartitionPlanSlot:
    """Starts a weighted partition plan slot in status requested."""
    return WeightedPartitionPlanSlot(
        code=code,
        name=name,
        unit="",
        rate=0.0,
        approved=False,
        schema_version=0,
        updated_at=0,
        status=WeightedPartitionPlanSlotStatus.REQUESTED,
    )


class WeightedPartitionPlanSlotRule(Protocol):
    """A rule a weighted partition plan slot must pass. Check returns its problems, or none."""

    def check(self, item: WeightedPartitionPlanSlot) -> list[str]: ...


@dataclass
class WeightedPartitionPlanSlotCodeLengthRule:
    max_length: int

    def check(self, item: WeightedPartitionPlanSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedPartitionPlanSlotCodePrefixRule:
    prefix: str

    def check(self, item: WeightedPartitionPlanSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedPartitionPlanSlotRateRangeRule:
    min: float
    max: float

    def check(self, item: WeightedPartitionPlanSlot) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class WeightedPartitionPlanSlotRequiredUnitRule:
    message: str

    def check(self, item: WeightedPartitionPlanSlot) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedPartitionPlanSlotValidator:
    """Runs every rule of a weighted partition plan slot."""

    rules: list[WeightedPartitionPlanSlotRule]

    def validate(self, item: WeightedPartitionPlanSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedPartitionPlanSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedPartitionPlanSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_partition_plan_slot_validator() -> WeightedPartitionPlanSlotValidator:
    return WeightedPartitionPlanSlotValidator(
        rules=[WeightedPartitionPlanSlotCodeLengthRule(max_length=32), WeightedPartitionPlanSlotCodePrefixRule(prefix="X"), WeightedPartitionPlanSlotRateRangeRule(min=0.6, max=4541.2), WeightedPartitionPlanSlotRequiredUnitRule(message="weighted partition plan slot needs a value")],
    )


class WeightedPartitionPlanSlotStore(Protocol):
    """Keeps weighted partition plan slots by code."""

    def find(self, code: str) -> WeightedPartitionPlanSlot | None: ...

    def save(self, item: WeightedPartitionPlanSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedPartitionPlanSlot]: ...


@dataclass
class MemoryWeightedPartitionPlanSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedPartitionPlanSlot]
    order: list[str]

    def find(self, code: str) -> WeightedPartitionPlanSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedPartitionPlanSlot) -> None:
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

    def list(self) -> list[WeightedPartitionPlanSlot]:
        out: list[WeightedPartitionPlanSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_partition_plan_slot_store() -> WeightedPartitionPlanSlotStore:
    return MemoryWeightedPartitionPlanSlotStore(items={}, order=[])


@dataclass
class CachedWeightedPartitionPlanSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedPartitionPlanSlotStore
    entries: dict[str, WeightedPartitionPlanSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedPartitionPlanSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedPartitionPlanSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedPartitionPlanSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedPartitionPlanSlot]:
        return self.inner.list()


def new_cached_weighted_partition_plan_slot_store(
    inner: MemoryWeightedPartitionPlanSlotStore,
    ttl: int,
    clock: Clock,
) -> WeightedPartitionPlanSlotStore:
    return CachedWeightedPartitionPlanSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedPartitionPlanSlotQuery:
    """Selects weighted partition plan slots. Empty fields match all."""

    unit: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedPartitionPlanSlot) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedPartitionPlanSlot]) -> list[WeightedPartitionPlanSlot]:
        matched: list[WeightedPartitionPlanSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_partition_plan_slots(
    store: WeightedPartitionPlanSlotStore,
    query: WeightedPartitionPlanSlotQuery,
) -> list[WeightedPartitionPlanSlot]:
    return query.apply(store.list())


class WeightedPartitionPlanSlotAdjuster(Protocol):
    """One step of the weighted partition plan slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedPartitionPlanSlot, value: float) -> float: ...


@dataclass
class PercentWeightedPartitionPlanSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedPartitionPlanSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingWeightedPartitionPlanSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedPartitionPlanSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class UnitWeightedPartitionPlanSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: WeightedPartitionPlanSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredWeightedPartitionPlanSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedPartitionPlanSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class WeightedPartitionPlanSlotEngine:
    """Runs the weighted partition plan slot steps in order and keeps a trace of each."""

    steps: list[WeightedPartitionPlanSlotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedPartitionPlanSlot) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[WeightedPartitionPlanSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_partition_plan_slot_engine() -> WeightedPartitionPlanSlotEngine:
    return WeightedPartitionPlanSlotEngine(
        steps=[PercentWeightedPartitionPlanSlotAdjuster(percent=-17.6), RoundingWeightedPartitionPlanSlotAdjuster(step=5.0), UnitWeightedPartitionPlanSlotAdjuster(factors={"retail": 0.93}), TieredWeightedPartitionPlanSlotAdjuster(bounds=[249.0, 394.0], rates=[0.93, 1.13])],
        trace=[],
        floor=4.2,
        ceiling=21936.0,
    )


@dataclass
class WeightedPartitionPlanSlotView:
    """How screens and exports show a weighted partition plan slot."""

    code: str
    name: str
    unit_text: str
    rate_text: str
    approved_text: str
    schema_version: str
    updated_at_text: str
    status_label: str


def to_weighted_partition_plan_slot_view(item: WeightedPartitionPlanSlot) -> WeightedPartitionPlanSlotView:
    return WeightedPartitionPlanSlotView(
        code=item.code,
        name=item.name,
        unit_text=item.unit,
        rate_text=format(item.rate, ".2f"),
        approved_text=f"{item.approved}",
        schema_version=str(item.schema_version),
        updated_at_text=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_partition_plan_slot_views(
    items: list[WeightedPartitionPlanSlot],
) -> list[WeightedPartitionPlanSlotView]:
    views: list[WeightedPartitionPlanSlotView] = []
    for item in items:
        views.append(to_weighted_partition_plan_slot_view(item))
    return views


def sum_weighted_partition_plan_slot_view(view: WeightedPartitionPlanSlotView) -> float:
    parsed_rate = float(view.rate_text)
    parsed_schema_version = int(view.schema_version)
    parsed_updated_at = int(view.updated_at_text)
    return parsed_rate + float(parsed_schema_version) + float(parsed_updated_at)


@dataclass
class WeightedPartitionPlanSlotReport:
    """Totals of weighted partition plan slots by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_weighted_partition_plan_slot_report(
    title: str,
    items: list[WeightedPartitionPlanSlot],
    clock: Clock,
) -> WeightedPartitionPlanSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return WeightedPartitionPlanSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedPartitionPlanSlotWorkflow:
    """Moves weighted partition plan slots through their life cycle and keeps a journal of what it did."""

    store: WeightedPartitionPlanSlotStore
    validator: WeightedPartitionPlanSlotValidator
    clock: Clock
    journal: list[str]
    engine: WeightedPartitionPlanSlotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted partition plan slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedPartitionPlanSlotStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted partition plan slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedPartitionPlanSlotStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted partition plan slot {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_weighted_partition_plan_slot_workflow(
    store: WeightedPartitionPlanSlotStore,
    clock: Clock,
) -> WeightedPartitionPlanSlotWorkflow:
    return WeightedPartitionPlanSlotWorkflow(
        store=store,
        validator=default_weighted_partition_plan_slot_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_partition_plan_slot_engine(),
    )


def weighted_partition_plan_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.26
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_weighted_partition_plan_slot_code(code: str) -> str:
    """Puts a weighted partition plan slot code in its canonical WPPS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WPPS-"):
        return clean
    return f"WPPS-{clean.replace(' ', '-')}"


def probe_weighted_partition_plan_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-partition-plan-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
