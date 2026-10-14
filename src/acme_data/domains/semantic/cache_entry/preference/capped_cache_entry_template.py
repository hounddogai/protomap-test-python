"""Capped cache entry templates: the record, its stores, calculation, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.baseline.adaptive_join_path_baseline import (
    AdaptiveJoinPathBaseline,
    classify_adaptive_join_path_baseline,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CappedCacheEntryTemplateStatus(StrEnum):
    """Where a capped cache entry template is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CappedCacheEntryTemplate:
    """A capped cache entry template. Its code is unique within a tenant."""

    code: str
    name: str
    owner_id: str
    schema_version: int
    row_count: int
    job_id: str
    sequence: int
    visible: bool
    locale: str
    duration_minutes: int
    discount: float
    status: CappedCacheEntryTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedCacheEntryTemplateStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CappedCacheEntryTemplateStatus) -> bool:
        match self.status:
            case CappedCacheEntryTemplateStatus.PROPOSED:
                match next_:
                    case CappedCacheEntryTemplateStatus.APPROVED | CappedCacheEntryTemplateStatus.REJECTED:
                        return True
                return False
            case CappedCacheEntryTemplateStatus.APPROVED:
                return next_ == CappedCacheEntryTemplateStatus.REJECTED
            case CappedCacheEntryTemplateStatus.REJECTED:
                return next_ == CappedCacheEntryTemplateStatus.WITHDRAWN
        return False

    def move_to(self, next_: CappedCacheEntryTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped cache entry template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_load(self) -> float:
        return round(float(self.schema_version) + float(self.sequence), 2)

    def copy(self) -> CappedCacheEntryTemplate:
        return CappedCacheEntryTemplate(
            code=self.code,
            name=self.name,
            owner_id=self.owner_id,
            schema_version=self.schema_version,
            row_count=self.row_count,
            job_id=self.job_id,
            sequence=self.sequence,
            visible=self.visible,
            locale=self.locale,
            duration_minutes=self.duration_minutes,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_capped_cache_entry_template(code: str, name: str) -> CappedCacheEntryTemplate:
    """Starts a capped cache entry template in status proposed."""
    return CappedCacheEntryTemplate(
        code=code,
        name=name,
        owner_id="",
        schema_version=0,
        row_count=0,
        job_id="",
        sequence=0,
        visible=False,
        locale="",
        duration_minutes=0,
        discount=0.0,
        status=CappedCacheEntryTemplateStatus.PROPOSED,
    )


class CappedCacheEntryTemplateStore(Protocol):
    """Keeps capped cache entry templates by code."""

    def find(self, code: str) -> CappedCacheEntryTemplate | None: ...

    def save(self, item: CappedCacheEntryTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedCacheEntryTemplate]: ...


@dataclass
class MemoryCappedCacheEntryTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedCacheEntryTemplate]
    order: list[str]

    def find(self, code: str) -> CappedCacheEntryTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedCacheEntryTemplate) -> None:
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

    def list(self) -> list[CappedCacheEntryTemplate]:
        out: list[CappedCacheEntryTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_cache_entry_template_store() -> CappedCacheEntryTemplateStore:
    return MemoryCappedCacheEntryTemplateStore(items={}, order=[])


@dataclass
class CachedCappedCacheEntryTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedCacheEntryTemplateStore
    entries: dict[str, CappedCacheEntryTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedCacheEntryTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedCacheEntryTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedCacheEntryTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedCacheEntryTemplate]:
        return self.inner.list()


def new_cached_capped_cache_entry_template_store(
    inner: MemoryCappedCacheEntryTemplateStore,
    ttl: int,
    clock: Clock,
) -> CappedCacheEntryTemplateStore:
    return CachedCappedCacheEntryTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedCacheEntryTemplateQuery:
    """Selects capped cache entry templates. Empty fields match all."""

    locale: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedCacheEntryTemplate) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedCacheEntryTemplate]) -> list[CappedCacheEntryTemplate]:
        matched: list[CappedCacheEntryTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_cache_entry_templates(
    store: CappedCacheEntryTemplateStore,
    query: CappedCacheEntryTemplateQuery,
) -> list[CappedCacheEntryTemplate]:
    return query.apply(store.list())


class CappedCacheEntryTemplateStep(Protocol):
    """One step of the capped cache entry template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedCacheEntryTemplate, value: float) -> float: ...


@dataclass
class FlaggedCappedCacheEntryTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedCacheEntryTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCappedCacheEntryTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedCacheEntryTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CappedCacheEntryTemplateSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: CappedCacheEntryTemplate, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class LocaleCappedCacheEntryTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: CappedCacheEntryTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentCappedCacheEntryTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedCacheEntryTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedCacheEntryTemplateEngine:
    """Runs the capped cache entry template steps in order and keeps a trace of each."""

    steps: list[CappedCacheEntryTemplateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedCacheEntryTemplate) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[CappedCacheEntryTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_cache_entry_template_engine(flags: Registry) -> CappedCacheEntryTemplateEngine:
    return CappedCacheEntryTemplateEngine(
        steps=[FlaggedCappedCacheEntryTemplateAdjuster(flags=flags, flag="capped-cache-entry-template-primary", percent=-5.5), TieredCappedCacheEntryTemplateAdjuster(bounds=[1706.0, 2999.0, 4100.0, 5078.0], rates=[0.97, 1.08, 1.11, 0.82]), CappedCacheEntryTemplateSequenceOffsetAdjuster(weight=1.91), LocaleCappedCacheEntryTemplateAdjuster(factors={"retail": 1.06, "west": 0.84}), PercentCappedCacheEntryTemplateAdjuster(percent=-4.0)],
        trace=[],
        floor=3.1,
        ceiling=29808.4,
    )


def probe_capped_cache_entry_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-cache-entry-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_capped_cache_entry_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def capped_cache_entry_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.93
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_adaptive_join_path_baselines_for_template(items: list[AdaptiveJoinPathBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_capped_cache_entry_templates_from_baseline(
    items: list[AdaptiveJoinPathBaseline],
) -> list[CappedCacheEntryTemplate]:
    out: list[CappedCacheEntryTemplate] = []
    for item in items:
        derived = new_capped_cache_entry_template(item.code + "-copy", item.label())
        out.append(derived)
    return out


def apply_capped_cache_entry_template(item: CappedCacheEntryTemplate) -> str:
    return classify_adaptive_join_path_baseline(item.projected_load())
