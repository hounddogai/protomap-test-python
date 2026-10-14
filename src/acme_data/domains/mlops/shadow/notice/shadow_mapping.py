"""Shadow mappings: the record, its validation rules, stores, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.milestone.manual_rollback_threshold import (
    ManualRollbackThreshold,
    classify_manual_rollback_threshold,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize, truncate


class ShadowMappingStatus(StrEnum):
    """Where a shadow mapping is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ShadowMapping:
    """One shadow mapping, with what the planners need to act on it."""

    code: str
    name: str
    currency: str
    phone: str
    label: str
    null_ratio: float
    sample_rate: float
    ceiling: float
    status: ShadowMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowMappingStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ShadowMappingStatus) -> bool:
        match self.status:
            case ShadowMappingStatus.CREATED:
                return next_ == ShadowMappingStatus.PUBLISHED or next_ == ShadowMappingStatus.RETIRED
            case ShadowMappingStatus.VALIDATED:
                match next_:
                    case ShadowMappingStatus.RETIRED:
                        return True
                return False
            case ShadowMappingStatus.PUBLISHED:
                match next_:
                    case ShadowMappingStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ShadowMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_load(self) -> float:
        return round(self.sample_rate * self.null_ratio, 2)

    def copy(self) -> ShadowMapping:
        return ShadowMapping(
            code=self.code,
            name=self.name,
            currency=self.currency,
            phone=self.phone,
            label=self.label,
            null_ratio=self.null_ratio,
            sample_rate=self.sample_rate,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_shadow_mapping(code: str, name: str) -> ShadowMapping:
    """Starts a shadow mapping in status created."""
    return ShadowMapping(
        code=code,
        name=name,
        currency="",
        phone="",
        label="",
        null_ratio=0.0,
        sample_rate=0.0,
        ceiling=0.0,
        status=ShadowMappingStatus.CREATED,
    )


class ShadowMappingRule(Protocol):
    """A rule a shadow mapping must pass. Check returns its problems, or none."""

    def check(self, item: ShadowMapping) -> list[str]: ...


@dataclass
class ShadowMappingRequiredCurrencyRule:
    message: str

    def check(self, item: ShadowMapping) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowMappingSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: ShadowMapping) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ShadowMappingRequiredNameRule:
    message: str

    def check(self, item: ShadowMapping) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowMappingNameLengthRule:
    max_length: int

    def check(self, item: ShadowMapping) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowMappingAllowedNameRule:
    allowed: list[str]

    def check(self, item: ShadowMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is inconsistent"]
        return []


@dataclass
class ShadowMappingValidator:
    """Runs every rule of a shadow mapping."""

    rules: list[ShadowMappingRule]

    def validate(self, item: ShadowMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ShadowMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ShadowMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_shadow_mapping_validator() -> ShadowMappingValidator:
    return ShadowMappingValidator(
        rules=[ShadowMappingRequiredCurrencyRule(message="shadow mapping needs an entry"), ShadowMappingSampleRateRangeRule(min=0.0, max=444.0), ShadowMappingRequiredNameRule(message="shadow mapping needs this field"), ShadowMappingNameLengthRule(max_length=16), ShadowMappingAllowedNameRule(allowed=["weighted"])],
    )


class ShadowMappingStore(Protocol):
    """Keeps shadow mappings by code."""

    def find(self, code: str) -> ShadowMapping | None: ...

    def save(self, item: ShadowMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ShadowMapping]: ...


@dataclass
class MemoryShadowMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ShadowMapping]
    order: list[str]

    def find(self, code: str) -> ShadowMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ShadowMapping) -> None:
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

    def list(self) -> list[ShadowMapping]:
        out: list[ShadowMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_shadow_mapping_store() -> ShadowMappingStore:
    return MemoryShadowMappingStore(items={}, order=[])


@dataclass
class CachedShadowMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryShadowMappingStore
    entries: dict[str, ShadowMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ShadowMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ShadowMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ShadowMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ShadowMapping]:
        return self.inner.list()


def new_cached_shadow_mapping_store(inner: MemoryShadowMappingStore, ttl: int, clock: Clock) -> ShadowMappingStore:
    return CachedShadowMappingStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ShadowMappingQuery:
    """Selects shadow mappings. Empty fields match all."""

    name: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ShadowMapping) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ShadowMapping]) -> list[ShadowMapping]:
        matched: list[ShadowMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_shadow_mappings(store: ShadowMappingStore, query: ShadowMappingQuery) -> list[ShadowMapping]:
    return query.apply(store.list())


class ShadowMappingModifier(Protocol):
    """One step of the shadow mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ShadowMapping, value: float) -> float: ...


@dataclass
class FlaggedShadowMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ShadowMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumShadowMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ShadowMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ShadowMappingNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: ShadowMapping, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class ShadowMappingEngine:
    """Runs the shadow mapping steps in order and keeps a trace of each."""

    steps: list[ShadowMappingModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ShadowMapping) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ShadowMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_shadow_mapping_engine(flags: Registry) -> ShadowMappingEngine:
    return ShadowMappingEngine(
        steps=[FlaggedShadowMappingAdjuster(flags=flags, flag="shadow-mapping-regional", percent=-4.8), MinimumShadowMappingAdjuster(minimum=34.9), ShadowMappingNullRatioOffsetAdjuster(weight=0.02)],
        trace=[],
        floor=2.1,
        ceiling=92550.7,
    )


@dataclass
class ShadowMappingView:
    """How screens and exports show a shadow mapping."""

    code: str
    name: str
    currency: str
    phone: str
    label: str
    null_ratio: str
    sample_rate: str
    ceiling: str
    status_label: str


def to_shadow_mapping_view(item: ShadowMapping) -> ShadowMappingView:
    return ShadowMappingView(
        code=truncate(item.code, 64),
        name=item.name,
        currency=item.currency,
        phone=item.phone,
        label=item.label,
        null_ratio=format(item.null_ratio, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_shadow_mapping_views(items: list[ShadowMapping]) -> list[ShadowMappingView]:
    views: list[ShadowMappingView] = []
    for item in items:
        views.append(to_shadow_mapping_view(item))
    return views


def sum_shadow_mapping_view(view: ShadowMappingView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_sample_rate = float(view.sample_rate)
    parsed_ceiling = float(view.ceiling)
    return parsed_null_ratio + parsed_sample_rate + parsed_ceiling


def classify_shadow_mapping(score: float) -> str:
    """Names the band a shadow mapping score falls in."""
    if score < 25.9:
        return "medium"
    if score < 34.8:
        return "critical"
    if score < 39.5:
        return "watch"
    return "elevated"


def shadow_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.48
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_shadow_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_manual_rollback_thresholds_for_mapping(items: list[ManualRollbackThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_shadow_mappings_from_threshold(items: list[ManualRollbackThreshold]) -> list[ShadowMapping]:
    out: list[ShadowMapping] = []
    for item in items:
        derived = new_shadow_mapping(item.code + "-copy", item.label())
        out.append(derived)
    return out


def allocate_shadow_mapping(item: ShadowMapping) -> str:
    return classify_manual_rollback_threshold(item.weighted_load())
