"""Query cost slots: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.threshold.global_query_cost_threshold import (
    global_query_cost_threshold_weight,
)
from acme_data.domains.costops.query_cost.threshold.query_cost_batch import QueryCostBatch
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class QueryCostSlotStatus(StrEnum):
    """Where a query cost slot is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class QueryCostSlot:
    """One query cost slot, with what the planners need to act on it."""

    code: str
    label: str
    quantity: int
    feature_name: str
    accuracy: float
    segment: str
    attributes: dict[str, str]
    watermark: int
    capacity: int
    weight: float
    status: QueryCostSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostSlotStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: QueryCostSlotStatus) -> bool:
        match self.status:
            case QueryCostSlotStatus.CREATED:
                match next_:
                    case QueryCostSlotStatus.VALIDATED | QueryCostSlotStatus.RETIRED:
                        return True
                return False
            case QueryCostSlotStatus.VALIDATED:
                match next_:
                    case QueryCostSlotStatus.RETIRED:
                        return True
                return False
            case QueryCostSlotStatus.PUBLISHED:
                return next_ == QueryCostSlotStatus.RETIRED
        return False

    def move_to(self, next_: QueryCostSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'query cost slot'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_exposure(self) -> float:
        return round(float(self.quantity) * float(self.capacity), 2)

    def copy(self) -> QueryCostSlot:
        return QueryCostSlot(
            code=self.code,
            label=self.label,
            quantity=self.quantity,
            feature_name=self.feature_name,
            accuracy=self.accuracy,
            segment=self.segment,
            attributes=self.attributes,
            watermark=self.watermark,
            capacity=self.capacity,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_query_cost_slot(code: str, label: str) -> QueryCostSlot:
    """Starts a query cost slot in status created."""
    return QueryCostSlot(
        code=code,
        label=label,
        quantity=0,
        feature_name="",
        accuracy=0.0,
        segment="",
        attributes={},
        watermark=0,
        capacity=0,
        weight=0.0,
        status=QueryCostSlotStatus.CREATED,
    )


class QueryCostSlotRule(Protocol):
    """A rule a query cost slot must pass. Check returns its problems, or none."""

    def check(self, item: QueryCostSlot) -> list[str]: ...


@dataclass
class QueryCostSlotWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: QueryCostSlot) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryCostSlotRequiredFeatureNameRule:
    message: str

    def check(self, item: QueryCostSlot) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostSlotCodeLengthRule:
    max_length: int

    def check(self, item: QueryCostSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostSlotCodePrefixRule:
    prefix: str

    def check(self, item: QueryCostSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QueryCostSlotValidator:
    """Runs every rule of a query cost slot."""

    rules: list[QueryCostSlotRule]

    def validate(self, item: QueryCostSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryCostSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryCostSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_cost_slot_validator() -> QueryCostSlotValidator:
    return QueryCostSlotValidator(
        rules=[QueryCostSlotWatermarkRangeRule(min=64, max=64), QueryCostSlotRequiredFeatureNameRule(message="query cost slot needs an entry"), QueryCostSlotCodeLengthRule(max_length=86400), QueryCostSlotCodePrefixRule(prefix="REF")],
    )


class QueryCostSlotStore(Protocol):
    """Keeps query cost slots by code."""

    def find(self, code: str) -> QueryCostSlot | None: ...

    def save(self, item: QueryCostSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryCostSlot]: ...


@dataclass
class MemoryQueryCostSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryCostSlot]
    order: list[str]

    def find(self, code: str) -> QueryCostSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryCostSlot) -> None:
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

    def list(self) -> list[QueryCostSlot]:
        out: list[QueryCostSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_cost_slot_store() -> QueryCostSlotStore:
    return MemoryQueryCostSlotStore(items={}, order=[])


@dataclass
class CachedQueryCostSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryCostSlotStore
    entries: dict[str, QueryCostSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryCostSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryCostSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryCostSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryCostSlot]:
        return self.inner.list()


def new_cached_query_cost_slot_store(inner: MemoryQueryCostSlotStore, ttl: int, clock: Clock) -> QueryCostSlotStore:
    return CachedQueryCostSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryCostSlotQuery:
    """Selects query cost slots. Empty fields match all."""

    segment: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryCostSlot) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryCostSlot]) -> list[QueryCostSlot]:
        matched: list[QueryCostSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_cost_slots(store: QueryCostSlotStore, query: QueryCostSlotQuery) -> list[QueryCostSlot]:
    return query.apply(store.list())


class QueryCostSlotModifier(Protocol):
    """One step of the query cost slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryCostSlot, value: float) -> float: ...


@dataclass
class FlaggedQueryCostSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QueryCostSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumQueryCostSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QueryCostSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentQueryCostSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryCostSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class QueryCostSlotWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: QueryCostSlot, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class SegmentQueryCostSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: QueryCostSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class QueryCostSlotEngine:
    """Runs the query cost slot steps in order and keeps a trace of each."""

    steps: list[QueryCostSlotModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: QueryCostSlot) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[QueryCostSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_query_cost_slot_engine(flags: Registry) -> QueryCostSlotEngine:
    return QueryCostSlotEngine(
        steps=[FlaggedQueryCostSlotAdjuster(flags=flags, flag="query-cost-slot-adaptive", percent=6.7), MinimumQueryCostSlotAdjuster(minimum=36.8), PercentQueryCostSlotAdjuster(percent=-2.0), QueryCostSlotWeightOffsetAdjuster(weight=1.65), SegmentQueryCostSlotAdjuster(factors={"central": 1.05, "east": 0.86})],
        trace=[],
        floor=3.4,
        ceiling=71039.5,
    )


@dataclass
class QueryCostSlotWorkflow:
    """Moves query cost slots through their life cycle and keeps a journal of what it did."""

    store: QueryCostSlotStore
    validator: QueryCostSlotValidator
    clock: Clock
    journal: list[str]
    engine: QueryCostSlotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryCostSlotStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryCostSlotStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost slot {code} not found")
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


def new_query_cost_slot_workflow(store: QueryCostSlotStore, clock: Clock, flags: Registry) -> QueryCostSlotWorkflow:
    return QueryCostSlotWorkflow(
        store=store,
        validator=default_query_cost_slot_validator(),
        clock=clock,
        journal=[],
        engine=default_query_cost_slot_engine(flags),
    )


def merge_query_cost_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_query_cost_slot_code(code: str) -> str:
    """Puts a query cost slot code in its canonical QCS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QCS-"):
        return clean
    return f"QCS-{clean.replace(' ', '-')}"


def probe_query_cost_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("query-cost-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_query_cost_batches_for_slot(items: list[QueryCostBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_query_cost_slots_from_batch(items: list[QueryCostBatch]) -> list[QueryCostSlot]:
    out: list[QueryCostSlot] = []
    for item in items:
        derived = new_query_cost_slot(item.code + "-next", item.label())
        out.append(derived)
    return out


def project_query_cost_slot(item: QueryCostSlot) -> float:
    return global_query_cost_threshold_weight(5, True)
