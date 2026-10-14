"""Strict guardrail mappings: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictGuardrailMappingStatus(StrEnum):
    """Where a strict guardrail mapping is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictGuardrailMapping:
    """A strict guardrail mapping. Its code is unique within a tenant."""

    code: str
    name: str
    updated_at: int
    phone: str
    partition: str
    description: str
    sequence: int
    batch_size: int
    region: str
    checksum: str
    revision: int
    status: StrictGuardrailMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictGuardrailMappingStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictGuardrailMappingStatus) -> bool:
        match self.status:
            case StrictGuardrailMappingStatus.OPEN:
                return next_ == StrictGuardrailMappingStatus.RESOLVED
            case StrictGuardrailMappingStatus.IN_REVIEW:
                return next_ == StrictGuardrailMappingStatus.RESOLVED
            case StrictGuardrailMappingStatus.RESOLVED:
                match next_:
                    case StrictGuardrailMappingStatus.REOPENED | StrictGuardrailMappingStatus.ARCHIVED:
                        return True
                return False
            case StrictGuardrailMappingStatus.REOPENED:
                match next_:
                    case StrictGuardrailMappingStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictGuardrailMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict guardrail mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{'strict guardrail mapping'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.sequence) + float(self.revision), 2)

    def copy(self) -> StrictGuardrailMapping:
        return StrictGuardrailMapping(
            code=self.code,
            name=self.name,
            updated_at=self.updated_at,
            phone=self.phone,
            partition=self.partition,
            description=self.description,
            sequence=self.sequence,
            batch_size=self.batch_size,
            region=self.region,
            checksum=self.checksum,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_strict_guardrail_mapping(code: str, name: str) -> StrictGuardrailMapping:
    """Starts a strict guardrail mapping in status open."""
    return StrictGuardrailMapping(
        code=code,
        name=name,
        updated_at=0,
        phone="",
        partition="",
        description="",
        sequence=0,
        batch_size=0,
        region="",
        checksum="",
        revision=0,
        status=StrictGuardrailMappingStatus.OPEN,
    )


class StrictGuardrailMappingRule(Protocol):
    """A rule a strict guardrail mapping must pass. Check returns its problems, or none."""

    def check(self, item: StrictGuardrailMapping) -> list[str]: ...


@dataclass
class StrictGuardrailMappingAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: StrictGuardrailMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is inconsistent"]
        return []


@dataclass
class StrictGuardrailMappingRequiredNameRule:
    message: str

    def check(self, item: StrictGuardrailMapping) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictGuardrailMappingNameLengthRule:
    max_length: int

    def check(self, item: StrictGuardrailMapping) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictGuardrailMappingBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: StrictGuardrailMapping) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictGuardrailMappingSequenceRangeRule:
    min: int
    max: int

    def check(self, item: StrictGuardrailMapping) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictGuardrailMappingRevisionRangeRule:
    min: int
    max: int

    def check(self, item: StrictGuardrailMapping) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictGuardrailMappingValidator:
    """Runs every rule of a strict guardrail mapping."""

    rules: list[StrictGuardrailMappingRule]

    def validate(self, item: StrictGuardrailMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictGuardrailMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictGuardrailMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_guardrail_mapping_validator() -> StrictGuardrailMappingValidator:
    return StrictGuardrailMappingValidator(
        rules=[StrictGuardrailMappingAllowedPartitionRule(allowed=["lenient", "adaptive", "global"]), StrictGuardrailMappingRequiredNameRule(message="strict guardrail mapping needs this field"), StrictGuardrailMappingNameLengthRule(max_length=32), StrictGuardrailMappingBatchSizeRangeRule(min=64, max=86400), StrictGuardrailMappingSequenceRangeRule(min=64, max=120), StrictGuardrailMappingRevisionRangeRule(min=3600, max=3600)],
    )


class StrictGuardrailMappingStore(Protocol):
    """Keeps strict guardrail mappings by code."""

    def find(self, code: str) -> StrictGuardrailMapping | None: ...

    def save(self, item: StrictGuardrailMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictGuardrailMapping]: ...


@dataclass
class MemoryStrictGuardrailMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictGuardrailMapping]
    order: list[str]

    def find(self, code: str) -> StrictGuardrailMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictGuardrailMapping) -> None:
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

    def list(self) -> list[StrictGuardrailMapping]:
        out: list[StrictGuardrailMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_guardrail_mapping_store() -> StrictGuardrailMappingStore:
    return MemoryStrictGuardrailMappingStore(items={}, order=[])


@dataclass
class CachedStrictGuardrailMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictGuardrailMappingStore
    entries: dict[str, StrictGuardrailMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictGuardrailMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictGuardrailMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictGuardrailMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictGuardrailMapping]:
        return self.inner.list()


def new_cached_strict_guardrail_mapping_store(
    inner: MemoryStrictGuardrailMappingStore,
    ttl: int,
    clock: Clock,
) -> StrictGuardrailMappingStore:
    return CachedStrictGuardrailMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictGuardrailMappingQuery:
    """Selects strict guardrail mappings. Empty fields match all."""

    region: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictGuardrailMapping) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictGuardrailMapping]) -> list[StrictGuardrailMapping]:
        matched: list[StrictGuardrailMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_guardrail_mappings(
    store: StrictGuardrailMappingStore,
    query: StrictGuardrailMappingQuery,
) -> list[StrictGuardrailMapping]:
    return query.apply(store.list())


class StrictGuardrailMappingStep(Protocol):
    """One step of the strict guardrail mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictGuardrailMapping, value: float) -> float: ...


@dataclass
class RoundingStrictGuardrailMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictGuardrailMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class StrictGuardrailMappingSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: StrictGuardrailMapping, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class CapStrictGuardrailMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictGuardrailMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumStrictGuardrailMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictGuardrailMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredStrictGuardrailMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictGuardrailMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StrictGuardrailMappingEngine:
    """Runs the strict guardrail mapping steps in order and keeps a trace of each."""

    steps: list[StrictGuardrailMappingStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StrictGuardrailMapping) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictGuardrailMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_strict_guardrail_mapping_engine() -> StrictGuardrailMappingEngine:
    return StrictGuardrailMappingEngine(
        steps=[RoundingStrictGuardrailMappingAdjuster(step=5.0), StrictGuardrailMappingSequenceOffsetAdjuster(weight=1.35), CapStrictGuardrailMappingAdjuster(cap=5261.0), MinimumStrictGuardrailMappingAdjuster(minimum=47.4), TieredStrictGuardrailMappingAdjuster(bounds=[215.0, 6574.0, 7670.0, 8767.0], rates=[1.18, 1.09, 0.91, 1.0])],
        trace=[],
        floor=2.3,
        ceiling=65153.3,
    )


@dataclass
class StrictGuardrailMappingReport:
    """Totals of strict guardrail mappings by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_strict_guardrail_mapping_report(
    title: str,
    items: list[StrictGuardrailMapping],
    clock: Clock,
) -> StrictGuardrailMappingReport:
    groups: dict[str, list[StrictGuardrailMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictGuardrailMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return StrictGuardrailMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_strict_guardrail_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-guardrail-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_strict_guardrail_mapping(score: float) -> str:
    """Names the band a strict guardrail mapping score falls in."""
    if score < 6.2:
        return "critical"
    if score < 13.1:
        return "watch"
    if score < 58.9:
        return "minimal"
    return "elevated"


def strict_guardrail_mapping_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
