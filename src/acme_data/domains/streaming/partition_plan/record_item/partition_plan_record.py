"""Partition plan records: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PartitionPlanRecordStatus(StrEnum):
    """Where a partition plan record is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PartitionPlanRecord:
    """A partition plan record. Its code is unique within a tenant."""

    code: str
    label: str
    drift: float
    timezone: str
    priority: int
    minimum: float
    created_at: int
    version: int
    status: PartitionPlanRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanRecordStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanRecordStatus) -> bool:
        match self.status:
            case PartitionPlanRecordStatus.CREATED:
                match next_:
                    case PartitionPlanRecordStatus.PUBLISHED | PartitionPlanRecordStatus.RETIRED:
                        return True
                return False
            case PartitionPlanRecordStatus.VALIDATED:
                return next_ == PartitionPlanRecordStatus.PUBLISHED
            case PartitionPlanRecordStatus.PUBLISHED:
                match next_:
                    case PartitionPlanRecordStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PartitionPlanRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_exposure(self) -> float:
        return round(float(self.created_at) + self.minimum, 2)

    def copy(self) -> PartitionPlanRecord:
        return PartitionPlanRecord(
            code=self.code,
            label=self.label,
            drift=self.drift,
            timezone=self.timezone,
            priority=self.priority,
            minimum=self.minimum,
            created_at=self.created_at,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_partition_plan_record(code: str, label: str) -> PartitionPlanRecord:
    """Starts a partition plan record in status created."""
    return PartitionPlanRecord(
        code=code,
        label=label,
        drift=0.0,
        timezone="",
        priority=0,
        minimum=0.0,
        created_at=0,
        version=0,
        status=PartitionPlanRecordStatus.CREATED,
    )


class PartitionPlanRecordRule(Protocol):
    """A rule a partition plan record must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanRecord) -> list[str]: ...


@dataclass
class PartitionPlanRecordPriorityRangeRule:
    min: int
    max: int

    def check(self, item: PartitionPlanRecord) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PartitionPlanRecordCodePrefixRule:
    prefix: str

    def check(self, item: PartitionPlanRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PartitionPlanRecordDriftRangeRule:
    min: float
    max: float

    def check(self, item: PartitionPlanRecord) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PartitionPlanRecordLabelLengthRule:
    max_length: int

    def check(self, item: PartitionPlanRecord) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanRecordAllowedLabelRule:
    allowed: list[str]

    def check(self, item: PartitionPlanRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is duplicated"]
        return []


@dataclass
class PartitionPlanRecordValidator:
    """Runs every rule of a partition plan record."""

    rules: list[PartitionPlanRecordRule]

    def validate(self, item: PartitionPlanRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PartitionPlanRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_record_validator() -> PartitionPlanRecordValidator:
    return PartitionPlanRecordValidator(
        rules=[PartitionPlanRecordPriorityRangeRule(min=120, max=1000), PartitionPlanRecordCodePrefixRule(prefix="Q"), PartitionPlanRecordDriftRangeRule(min=1.0, max=2194.7), PartitionPlanRecordLabelLengthRule(max_length=86400), PartitionPlanRecordAllowedLabelRule(allowed=["capped", "adaptive", "capped"])],
    )


class PartitionPlanRecordStore(Protocol):
    """Keeps partition plan records by code."""

    def find(self, code: str) -> PartitionPlanRecord | None: ...

    def save(self, item: PartitionPlanRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PartitionPlanRecord]: ...


@dataclass
class MemoryPartitionPlanRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PartitionPlanRecord]
    order: list[str]

    def find(self, code: str) -> PartitionPlanRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PartitionPlanRecord) -> None:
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

    def list(self) -> list[PartitionPlanRecord]:
        out: list[PartitionPlanRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_partition_plan_record_store() -> PartitionPlanRecordStore:
    return MemoryPartitionPlanRecordStore(items={}, order=[])


@dataclass
class CachedPartitionPlanRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPartitionPlanRecordStore
    entries: dict[str, PartitionPlanRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PartitionPlanRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PartitionPlanRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PartitionPlanRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PartitionPlanRecord]:
        return self.inner.list()


def new_cached_partition_plan_record_store(
    inner: MemoryPartitionPlanRecordStore,
    ttl: int,
    clock: Clock,
) -> PartitionPlanRecordStore:
    return CachedPartitionPlanRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PartitionPlanRecordQuery:
    """Selects partition plan records. Empty fields match all."""

    label: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PartitionPlanRecord) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PartitionPlanRecord]) -> list[PartitionPlanRecord]:
        matched: list[PartitionPlanRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_partition_plan_records(
    store: PartitionPlanRecordStore,
    query: PartitionPlanRecordQuery,
) -> list[PartitionPlanRecord]:
    return query.apply(store.list())


class PartitionPlanRecordModifier(Protocol):
    """One step of the partition plan record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PartitionPlanRecord, value: float) -> float: ...


@dataclass
class CapPartitionPlanRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PartitionPlanRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentPartitionPlanRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PartitionPlanRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPartitionPlanRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PartitionPlanRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PartitionPlanRecordVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: PartitionPlanRecord, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class MinimumPartitionPlanRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PartitionPlanRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredPartitionPlanRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PartitionPlanRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PartitionPlanRecordEngine:
    """Runs the partition plan record steps in order and keeps a trace of each."""

    steps: list[PartitionPlanRecordModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PartitionPlanRecord) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PartitionPlanRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_partition_plan_record_engine() -> PartitionPlanRecordEngine:
    return PartitionPlanRecordEngine(
        steps=[CapPartitionPlanRecordAdjuster(cap=39127.0), PercentPartitionPlanRecordAdjuster(percent=-15.2), RoundingPartitionPlanRecordAdjuster(step=0.25), PartitionPlanRecordVersionOffsetAdjuster(weight=1.26), MinimumPartitionPlanRecordAdjuster(minimum=37.4), TieredPartitionPlanRecordAdjuster(bounds=[3196.0, 4061.0, 8508.0, 9438.0], rates=[0.81, 1.19, 1.19, 1.05])],
        trace=[],
        floor=3.5,
        ceiling=95948.4,
    )


@dataclass
class PartitionPlanRecordView:
    """How screens and exports show a partition plan record."""

    code: str
    label_text: str
    drift_text: str
    timezone_text: str
    priority: str
    minimum_text: str
    created_at_text: str
    version: str
    status_label: str


def to_partition_plan_record_view(item: PartitionPlanRecord) -> PartitionPlanRecordView:
    return PartitionPlanRecordView(
        code=item.code,
        label_text=item.label,
        drift_text=format(item.drift, ".2f"),
        timezone_text=truncate(item.timezone, 120),
        priority=str(item.priority),
        minimum_text=format(item.minimum, ".2f"),
        created_at_text=str(item.created_at),
        version=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_partition_plan_record_views(items: list[PartitionPlanRecord]) -> list[PartitionPlanRecordView]:
    views: list[PartitionPlanRecordView] = []
    for item in items:
        views.append(to_partition_plan_record_view(item))
    return views


def sum_partition_plan_record_view(view: PartitionPlanRecordView) -> float:
    parsed_drift = float(view.drift_text)
    parsed_priority = int(view.priority)
    parsed_minimum = float(view.minimum_text)
    return parsed_drift + float(parsed_priority) + parsed_minimum


@dataclass
class PartitionPlanRecordWorkflow:
    """Moves partition plan records through their life cycle and keeps a journal of what it did."""

    store: PartitionPlanRecordStore
    validator: PartitionPlanRecordValidator
    clock: Clock
    journal: list[str]
    engine: PartitionPlanRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan record {code} not found")
        self.validator.require_valid(item)
        item.move_to(PartitionPlanRecordStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PartitionPlanRecordStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan record {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_partition_plan_record_workflow(
    store: PartitionPlanRecordStore,
    clock: Clock,
) -> PartitionPlanRecordWorkflow:
    return PartitionPlanRecordWorkflow(
        store=store,
        validator=default_partition_plan_record_validator(),
        clock=clock,
        journal=[],
        engine=default_partition_plan_record_engine(),
    )


def merge_partition_plan_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_partition_plan_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("partition-plan-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def partition_plan_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def classify_partition_plan_record(score: float) -> str:
    """Names the band a partition plan record score falls in."""
    if score < 18.0:
        return "minimal"
    if score < 38.6:
        return "medium"
    if score < 66.9:
        return "high"
    return "elevated"
