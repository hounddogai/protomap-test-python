"""Partition plan mappings: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class PartitionPlanMappingStatus(StrEnum):
    """Where a partition plan mapping is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PartitionPlanMapping:
    """One partition plan mapping, with what the planners need to act on it."""

    code: str
    name: str
    retries: int
    created_at: int
    priority: int
    pinned: bool
    status: PartitionPlanMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanMappingStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanMappingStatus) -> bool:
        match self.status:
            case PartitionPlanMappingStatus.CREATED:
                match next_:
                    case PartitionPlanMappingStatus.VALIDATED:
                        return True
                return False
            case PartitionPlanMappingStatus.VALIDATED:
                match next_:
                    case PartitionPlanMappingStatus.PUBLISHED | PartitionPlanMappingStatus.RETIRED:
                        return True
                return False
            case PartitionPlanMappingStatus.PUBLISHED:
                return next_ == PartitionPlanMappingStatus.RETIRED
        return False

    def move_to(self, next_: PartitionPlanMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'partition plan mapping'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.priority) + float(self.created_at), 2)

    def copy(self) -> PartitionPlanMapping:
        return PartitionPlanMapping(
            code=self.code,
            name=self.name,
            retries=self.retries,
            created_at=self.created_at,
            priority=self.priority,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_partition_plan_mapping(code: str, name: str) -> PartitionPlanMapping:
    """Starts a partition plan mapping in status created."""
    return PartitionPlanMapping(
        code=code,
        name=name,
        retries=0,
        created_at=0,
        priority=0,
        pinned=False,
        status=PartitionPlanMappingStatus.CREATED,
    )


class PartitionPlanMappingRule(Protocol):
    """A rule a partition plan mapping must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanMapping) -> list[str]: ...


@dataclass
class PartitionPlanMappingRetriesRangeRule:
    min: int
    max: int

    def check(self, item: PartitionPlanMapping) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class PartitionPlanMappingPinnedGuardRule:
    limit: int

    def check(self, item: PartitionPlanMapping) -> list[str]:
        if item.pinned and item.retries > self.limit:
            return [f"retries {item.retries} exceeds {self.limit} while pinned"]
        return []


@dataclass
class PartitionPlanMappingPriorityRangeRule:
    min: int
    max: int

    def check(self, item: PartitionPlanMapping) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class PartitionPlanMappingRequiredNameRule:
    message: str

    def check(self, item: PartitionPlanMapping) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanMappingRequiredCodeRule:
    message: str

    def check(self, item: PartitionPlanMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanMappingCodeLengthRule:
    max_length: int

    def check(self, item: PartitionPlanMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanMappingValidator:
    """Runs every rule of a partition plan mapping."""

    rules: list[PartitionPlanMappingRule]

    def validate(self, item: PartitionPlanMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PartitionPlanMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_mapping_validator() -> PartitionPlanMappingValidator:
    return PartitionPlanMappingValidator(
        rules=[PartitionPlanMappingRetriesRangeRule(min=255, max=86400), PartitionPlanMappingPinnedGuardRule(limit=16), PartitionPlanMappingPriorityRangeRule(min=16, max=80), PartitionPlanMappingRequiredNameRule(message="partition plan mapping needs an entry"), PartitionPlanMappingRequiredCodeRule(message="partition plan mapping needs this field"), PartitionPlanMappingCodeLengthRule(max_length=1000)],
    )


class PartitionPlanMappingStore(Protocol):
    """Keeps partition plan mappings by code."""

    def find(self, code: str) -> PartitionPlanMapping | None: ...

    def save(self, item: PartitionPlanMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PartitionPlanMapping]: ...


@dataclass
class MemoryPartitionPlanMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PartitionPlanMapping]
    order: list[str]

    def find(self, code: str) -> PartitionPlanMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PartitionPlanMapping) -> None:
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

    def list(self) -> list[PartitionPlanMapping]:
        out: list[PartitionPlanMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_partition_plan_mapping_store() -> PartitionPlanMappingStore:
    return MemoryPartitionPlanMappingStore(items={}, order=[])


@dataclass
class CachedPartitionPlanMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPartitionPlanMappingStore
    entries: dict[str, PartitionPlanMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PartitionPlanMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PartitionPlanMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PartitionPlanMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PartitionPlanMapping]:
        return self.inner.list()


def new_cached_partition_plan_mapping_store(
    inner: MemoryPartitionPlanMappingStore,
    ttl: int,
    clock: Clock,
) -> PartitionPlanMappingStore:
    return CachedPartitionPlanMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PartitionPlanMappingQuery:
    """Selects partition plan mappings. Empty fields match all."""

    name: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: PartitionPlanMapping) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PartitionPlanMapping]) -> list[PartitionPlanMapping]:
        matched: list[PartitionPlanMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_partition_plan_mappings(
    store: PartitionPlanMappingStore,
    query: PartitionPlanMappingQuery,
) -> list[PartitionPlanMapping]:
    return query.apply(store.list())


class PartitionPlanMappingAdjuster(Protocol):
    """One step of the partition plan mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PartitionPlanMapping, value: float) -> float: ...


@dataclass
class RoundingPartitionPlanMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PartitionPlanMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedPartitionPlanMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PartitionPlanMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PartitionPlanMappingCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: PartitionPlanMapping, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class PercentPartitionPlanMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PartitionPlanMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPartitionPlanMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PartitionPlanMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NamePartitionPlanMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: PartitionPlanMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PartitionPlanMappingEngine:
    """Runs the partition plan mapping steps in order and keeps a trace of each."""

    steps: list[PartitionPlanMappingAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PartitionPlanMapping) -> float:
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

    def evaluate_all(self, items: list[PartitionPlanMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_partition_plan_mapping_engine(flags: Registry) -> PartitionPlanMappingEngine:
    return PartitionPlanMappingEngine(
        steps=[RoundingPartitionPlanMappingAdjuster(step=0.25), FlaggedPartitionPlanMappingAdjuster(flags=flags, flag="partition-plan-mapping-weighted", percent=7.0), PartitionPlanMappingCreatedAtOffsetAdjuster(weight=1.33), PercentPartitionPlanMappingAdjuster(percent=-13.5), CapPartitionPlanMappingAdjuster(cap=3814.0), NamePartitionPlanMappingAdjuster(factors={"central": 1.22})],
        trace=[],
        floor=3.4,
        ceiling=42129.4,
    )


@dataclass
class PartitionPlanMappingDesk:
    """Moves partition plan mappings through their life cycle and keeps a journal of what it did."""

    store: PartitionPlanMappingStore
    validator: PartitionPlanMappingValidator
    clock: Clock
    journal: list[str]
    engine: PartitionPlanMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(PartitionPlanMappingStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PartitionPlanMappingStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan mapping {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_partition_plan_mapping_desk(
    store: PartitionPlanMappingStore,
    clock: Clock,
    flags: Registry,
) -> PartitionPlanMappingDesk:
    return PartitionPlanMappingDesk(
        store=store,
        validator=default_partition_plan_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_partition_plan_mapping_engine(flags),
    )


def merge_partition_plan_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def partition_plan_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 41362.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 41362.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_partition_plan_mapping(score: float) -> str:
    """Names the band a partition plan mapping score falls in."""
    if score < 19.5:
        return "elevated"
    if score < 35.9:
        return "ok"
    return "minimal"
