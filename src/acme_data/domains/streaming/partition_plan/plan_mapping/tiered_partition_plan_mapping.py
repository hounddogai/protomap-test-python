"""Tiered partition plan mappings: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize


class TieredPartitionPlanMappingStatus(StrEnum):
    """Where a tiered partition plan mapping is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TieredPartitionPlanMapping:
    """A tiered partition plan mapping. Its code is unique within a tenant."""

    code: str
    name: str
    starts_at: int
    discount: float
    duration_minutes: int
    margin: float
    status: TieredPartitionPlanMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredPartitionPlanMappingStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TieredPartitionPlanMappingStatus) -> bool:
        match self.status:
            case TieredPartitionPlanMappingStatus.OPEN:
                return next_ == TieredPartitionPlanMappingStatus.IN_REVIEW or next_ == TieredPartitionPlanMappingStatus.ARCHIVED
            case TieredPartitionPlanMappingStatus.IN_REVIEW:
                match next_:
                    case TieredPartitionPlanMappingStatus.RESOLVED | TieredPartitionPlanMappingStatus.REOPENED:
                        return True
                return False
            case TieredPartitionPlanMappingStatus.RESOLVED:
                return next_ == TieredPartitionPlanMappingStatus.REOPENED or next_ == TieredPartitionPlanMappingStatus.ARCHIVED
            case TieredPartitionPlanMappingStatus.REOPENED:
                match next_:
                    case TieredPartitionPlanMappingStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredPartitionPlanMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered partition plan mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'tiered partition plan mapping'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(self.margin + float(self.duration_minutes), 2)

    def copy(self) -> TieredPartitionPlanMapping:
        return TieredPartitionPlanMapping(
            code=self.code,
            name=self.name,
            starts_at=self.starts_at,
            discount=self.discount,
            duration_minutes=self.duration_minutes,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_tiered_partition_plan_mapping(code: str, name: str) -> TieredPartitionPlanMapping:
    """Starts a tiered partition plan mapping in status open."""
    return TieredPartitionPlanMapping(
        code=code,
        name=name,
        starts_at=0,
        discount=0.0,
        duration_minutes=0,
        margin=0.0,
        status=TieredPartitionPlanMappingStatus.OPEN,
    )


class TieredPartitionPlanMappingRule(Protocol):
    """A rule a tiered partition plan mapping must pass. Check returns its problems, or none."""

    def check(self, item: TieredPartitionPlanMapping) -> list[str]: ...


@dataclass
class TieredPartitionPlanMappingDiscountRangeRule:
    min: float
    max: float

    def check(self, item: TieredPartitionPlanMapping) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class TieredPartitionPlanMappingStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: TieredPartitionPlanMapping) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class TieredPartitionPlanMappingNameLengthRule:
    max_length: int

    def check(self, item: TieredPartitionPlanMapping) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredPartitionPlanMappingValidator:
    """Runs every rule of a tiered partition plan mapping."""

    rules: list[TieredPartitionPlanMappingRule]

    def validate(self, item: TieredPartitionPlanMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredPartitionPlanMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredPartitionPlanMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_partition_plan_mapping_validator() -> TieredPartitionPlanMappingValidator:
    return TieredPartitionPlanMappingValidator(
        rules=[TieredPartitionPlanMappingDiscountRangeRule(min=3.3, max=4873.5), TieredPartitionPlanMappingStartsAtRangeRule(min=80, max=3600), TieredPartitionPlanMappingNameLengthRule(max_length=1000)],
    )


class TieredPartitionPlanMappingStore(Protocol):
    """Keeps tiered partition plan mappings by code."""

    def find(self, code: str) -> TieredPartitionPlanMapping | None: ...

    def save(self, item: TieredPartitionPlanMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredPartitionPlanMapping]: ...


@dataclass
class MemoryTieredPartitionPlanMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredPartitionPlanMapping]
    order: list[str]

    def find(self, code: str) -> TieredPartitionPlanMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredPartitionPlanMapping) -> None:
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

    def list(self) -> list[TieredPartitionPlanMapping]:
        out: list[TieredPartitionPlanMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_partition_plan_mapping_store() -> TieredPartitionPlanMappingStore:
    return MemoryTieredPartitionPlanMappingStore(items={}, order=[])


@dataclass
class CachedTieredPartitionPlanMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredPartitionPlanMappingStore
    entries: dict[str, TieredPartitionPlanMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredPartitionPlanMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredPartitionPlanMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredPartitionPlanMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredPartitionPlanMapping]:
        return self.inner.list()


def new_cached_tiered_partition_plan_mapping_store(
    inner: MemoryTieredPartitionPlanMappingStore,
    ttl: int,
    clock: Clock,
) -> TieredPartitionPlanMappingStore:
    return CachedTieredPartitionPlanMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredPartitionPlanMappingQuery:
    """Selects tiered partition plan mappings. Empty fields match all."""

    name: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredPartitionPlanMapping) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredPartitionPlanMapping]) -> list[TieredPartitionPlanMapping]:
        matched: list[TieredPartitionPlanMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_partition_plan_mappings(
    store: TieredPartitionPlanMappingStore,
    query: TieredPartitionPlanMappingQuery,
) -> list[TieredPartitionPlanMapping]:
    return query.apply(store.list())


class TieredPartitionPlanMappingStep(Protocol):
    """One step of the tiered partition plan mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredPartitionPlanMapping, value: float) -> float: ...


@dataclass
class PercentTieredPartitionPlanMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredPartitionPlanMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumTieredPartitionPlanMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredPartitionPlanMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredPartitionPlanMappingStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: TieredPartitionPlanMapping, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class FlaggedTieredPartitionPlanMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredPartitionPlanMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameTieredPartitionPlanMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: TieredPartitionPlanMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredPartitionPlanMappingEngine:
    """Runs the tiered partition plan mapping steps in order and keeps a trace of each."""

    steps: list[TieredPartitionPlanMappingStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredPartitionPlanMapping) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[TieredPartitionPlanMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_partition_plan_mapping_engine(flags: Registry) -> TieredPartitionPlanMappingEngine:
    return TieredPartitionPlanMappingEngine(
        steps=[PercentTieredPartitionPlanMappingAdjuster(percent=-10.7), MinimumTieredPartitionPlanMappingAdjuster(minimum=13.3), TieredPartitionPlanMappingStartsAtOffsetAdjuster(weight=1.02), FlaggedTieredPartitionPlanMappingAdjuster(flags=flags, flag="tiered-partition-plan-mapping-default", percent=9.2), NameTieredPartitionPlanMappingAdjuster(factors={"north": 1.4})],
        trace=[],
        floor=2.9,
        ceiling=35901.4,
    )


@dataclass
class TieredPartitionPlanMappingView:
    """How screens and exports show a tiered partition plan mapping."""

    code: str
    name: str
    starts_at: str
    discount: str
    duration_minutes: str
    margin_text: str
    status_label: str


def to_tiered_partition_plan_mapping_view(item: TieredPartitionPlanMapping) -> TieredPartitionPlanMappingView:
    return TieredPartitionPlanMappingView(
        code=item.code,
        name=item.name,
        starts_at=str(item.starts_at),
        discount=format(item.discount, ".2f"),
        duration_minutes=str(item.duration_minutes),
        margin_text=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_partition_plan_mapping_views(
    items: list[TieredPartitionPlanMapping],
) -> list[TieredPartitionPlanMappingView]:
    views: list[TieredPartitionPlanMappingView] = []
    for item in items:
        views.append(to_tiered_partition_plan_mapping_view(item))
    return views


def sum_tiered_partition_plan_mapping_view(view: TieredPartitionPlanMappingView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_discount = float(view.discount)
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_starts_at) + parsed_discount + float(parsed_duration_minutes)


def classify_tiered_partition_plan_mapping(score: float) -> str:
    """Names the band a tiered partition plan mapping score falls in."""
    if score < 8.9:
        return "elevated"
    if score < 34.6:
        return "minimal"
    return "watch"


def normalize_tiered_partition_plan_mapping_code(code: str) -> str:
    """Puts a tiered partition plan mapping code in its canonical TPPM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TPPM-"):
        return clean
    return f"TPPM-{clean.replace(' ', '-')}"
