"""Scheduled evaluation mappings: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduledEvaluationMappingStatus(StrEnum):
    """Where a scheduled evaluation mapping is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ScheduledEvaluationMapping:
    """The record of a scheduled evaluation mapping and its current status."""

    code: str
    label: str
    name: str
    duration_minutes: int
    checksum: str
    created_at: int
    job_id: str
    budget: float
    revision: int
    sample_rate: float
    unit: str
    status: ScheduledEvaluationMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledEvaluationMappingStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledEvaluationMappingStatus) -> bool:
        match self.status:
            case ScheduledEvaluationMappingStatus.CREATED:
                match next_:
                    case ScheduledEvaluationMappingStatus.PUBLISHED:
                        return True
                return False
            case ScheduledEvaluationMappingStatus.VALIDATED:
                match next_:
                    case ScheduledEvaluationMappingStatus.PUBLISHED | ScheduledEvaluationMappingStatus.RETIRED:
                        return True
                return False
            case ScheduledEvaluationMappingStatus.PUBLISHED:
                match next_:
                    case ScheduledEvaluationMappingStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledEvaluationMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled evaluation mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_exposure(self) -> float:
        return round(self.sample_rate - float(self.created_at), 2)

    def copy(self) -> ScheduledEvaluationMapping:
        return ScheduledEvaluationMapping(
            code=self.code,
            label=self.label,
            name=self.name,
            duration_minutes=self.duration_minutes,
            checksum=self.checksum,
            created_at=self.created_at,
            job_id=self.job_id,
            budget=self.budget,
            revision=self.revision,
            sample_rate=self.sample_rate,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_scheduled_evaluation_mapping(code: str, label: str) -> ScheduledEvaluationMapping:
    """Starts a scheduled evaluation mapping in status created."""
    return ScheduledEvaluationMapping(
        code=code,
        label=label,
        name="",
        duration_minutes=0,
        checksum="",
        created_at=0,
        job_id="",
        budget=0.0,
        revision=0,
        sample_rate=0.0,
        unit="",
        status=ScheduledEvaluationMappingStatus.CREATED,
    )


class ScheduledEvaluationMappingRule(Protocol):
    """A rule a scheduled evaluation mapping must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledEvaluationMapping) -> list[str]: ...


@dataclass
class ScheduledEvaluationMappingAllowedNameRule:
    allowed: list[str]

    def check(self, item: ScheduledEvaluationMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is below minimum"]
        return []


@dataclass
class ScheduledEvaluationMappingCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledEvaluationMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledEvaluationMappingLabelLengthRule:
    max_length: int

    def check(self, item: ScheduledEvaluationMapping) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledEvaluationMappingRequiredLabelRule:
    message: str

    def check(self, item: ScheduledEvaluationMapping) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledEvaluationMappingValidator:
    """Runs every rule of a scheduled evaluation mapping."""

    rules: list[ScheduledEvaluationMappingRule]

    def validate(self, item: ScheduledEvaluationMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledEvaluationMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledEvaluationMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_evaluation_mapping_validator() -> ScheduledEvaluationMappingValidator:
    return ScheduledEvaluationMappingValidator(
        rules=[ScheduledEvaluationMappingAllowedNameRule(allowed=["scheduled", "lenient"]), ScheduledEvaluationMappingCodeLengthRule(max_length=120), ScheduledEvaluationMappingLabelLengthRule(max_length=16), ScheduledEvaluationMappingRequiredLabelRule(message="scheduled evaluation mapping needs this field")],
    )


class ScheduledEvaluationMappingStore(Protocol):
    """Keeps scheduled evaluation mappings by code."""

    def find(self, code: str) -> ScheduledEvaluationMapping | None: ...

    def save(self, item: ScheduledEvaluationMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledEvaluationMapping]: ...


@dataclass
class MemoryScheduledEvaluationMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledEvaluationMapping]
    order: list[str]

    def find(self, code: str) -> ScheduledEvaluationMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledEvaluationMapping) -> None:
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

    def list(self) -> list[ScheduledEvaluationMapping]:
        out: list[ScheduledEvaluationMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_evaluation_mapping_store() -> ScheduledEvaluationMappingStore:
    return MemoryScheduledEvaluationMappingStore(items={}, order=[])


@dataclass
class CachedScheduledEvaluationMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledEvaluationMappingStore
    entries: dict[str, ScheduledEvaluationMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledEvaluationMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledEvaluationMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledEvaluationMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledEvaluationMapping]:
        return self.inner.list()


def new_cached_scheduled_evaluation_mapping_store(
    inner: MemoryScheduledEvaluationMappingStore,
    ttl: int,
    clock: Clock,
) -> ScheduledEvaluationMappingStore:
    return CachedScheduledEvaluationMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledEvaluationMappingQuery:
    """Selects scheduled evaluation mappings. Empty fields match all."""

    unit: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledEvaluationMapping) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledEvaluationMapping]) -> list[ScheduledEvaluationMapping]:
        matched: list[ScheduledEvaluationMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_evaluation_mappings(
    store: ScheduledEvaluationMappingStore,
    query: ScheduledEvaluationMappingQuery,
) -> list[ScheduledEvaluationMapping]:
    return query.apply(store.list())


class ScheduledEvaluationMappingAdjuster(Protocol):
    """One step of the scheduled evaluation mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledEvaluationMapping, value: float) -> float: ...


@dataclass
class MinimumScheduledEvaluationMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledEvaluationMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedScheduledEvaluationMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledEvaluationMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentScheduledEvaluationMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledEvaluationMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredScheduledEvaluationMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledEvaluationMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ScheduledEvaluationMappingEngine:
    """Runs the scheduled evaluation mapping steps in order and keeps a trace of each."""

    steps: list[ScheduledEvaluationMappingAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduledEvaluationMapping) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledEvaluationMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_scheduled_evaluation_mapping_engine(flags: Registry) -> ScheduledEvaluationMappingEngine:
    return ScheduledEvaluationMappingEngine(
        steps=[MinimumScheduledEvaluationMappingAdjuster(minimum=20.9), FlaggedScheduledEvaluationMappingAdjuster(flags=flags, flag="scheduled-evaluation-mapping-lenient", percent=-1.1), PercentScheduledEvaluationMappingAdjuster(percent=-13.1), TieredScheduledEvaluationMappingAdjuster(bounds=[2847.0, 6633.0], rates=[1.15, 1.08])],
        trace=[],
        floor=1.0,
        ceiling=45843.9,
    )


@dataclass
class ScheduledEvaluationMappingDesk:
    """Moves scheduled evaluation mappings through their life cycle and keeps a journal of what it did."""

    store: ScheduledEvaluationMappingStore
    validator: ScheduledEvaluationMappingValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledEvaluationMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled evaluation mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledEvaluationMappingStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled evaluation mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledEvaluationMappingStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled evaluation mapping {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_scheduled_evaluation_mapping_desk(
    store: ScheduledEvaluationMappingStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledEvaluationMappingDesk:
    return ScheduledEvaluationMappingDesk(
        store=store,
        validator=default_scheduled_evaluation_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_evaluation_mapping_engine(flags),
    )


def probe_scheduled_evaluation_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-evaluation-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def scheduled_evaluation_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 22692.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 22692.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_scheduled_evaluation_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_evaluation_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
