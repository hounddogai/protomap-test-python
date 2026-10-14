"""Cache entry slots: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.exception.seasonal_query_plan_audit import SeasonalQueryPlanAudit
from acme_data.domains.semantic.query_plan.exception.tiered_query_plan_request import (
    normalize_tiered_query_plan_request_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CacheEntrySlotStatus(StrEnum):
    """Where a cache entry slot is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CacheEntrySlot:
    """A cache entry slot. Its code is unique within a tenant."""

    code: str
    title: str
    accuracy: float
    version: int
    row_count: int
    source: str
    status: CacheEntrySlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntrySlotStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CacheEntrySlotStatus) -> bool:
        match self.status:
            case CacheEntrySlotStatus.NEW:
                return next_ == CacheEntrySlotStatus.QUEUED or next_ == CacheEntrySlotStatus.RUNNING
            case CacheEntrySlotStatus.QUEUED:
                match next_:
                    case CacheEntrySlotStatus.RUNNING | CacheEntrySlotStatus.FAILED:
                        return True
                return False
            case CacheEntrySlotStatus.RUNNING:
                return next_ == CacheEntrySlotStatus.DONE
            case CacheEntrySlotStatus.DONE:
                match next_:
                    case CacheEntrySlotStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: CacheEntrySlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_value(self) -> float:
        return round(float(self.row_count) * self.accuracy, 2)

    def copy(self) -> CacheEntrySlot:
        return CacheEntrySlot(
            code=self.code,
            title=self.title,
            accuracy=self.accuracy,
            version=self.version,
            row_count=self.row_count,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_cache_entry_slot(code: str, title: str) -> CacheEntrySlot:
    """Starts a cache entry slot in status new."""
    return CacheEntrySlot(
        code=code,
        title=title,
        accuracy=0.0,
        version=0,
        row_count=0,
        source="",
        status=CacheEntrySlotStatus.NEW,
    )


class CacheEntrySlotRule(Protocol):
    """A rule a cache entry slot must pass. Check returns its problems, or none."""

    def check(self, item: CacheEntrySlot) -> list[str]: ...


@dataclass
class CacheEntrySlotVersionRangeRule:
    min: int
    max: int

    def check(self, item: CacheEntrySlot) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class CacheEntrySlotTitleLengthRule:
    max_length: int

    def check(self, item: CacheEntrySlot) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntrySlotRowCountRangeRule:
    min: int
    max: int

    def check(self, item: CacheEntrySlot) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class CacheEntrySlotCodeLengthRule:
    max_length: int

    def check(self, item: CacheEntrySlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntrySlotCodePrefixRule:
    prefix: str

    def check(self, item: CacheEntrySlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CacheEntrySlotAllowedTitleRule:
    allowed: list[str]

    def check(self, item: CacheEntrySlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is blocked"]
        return []


@dataclass
class CacheEntrySlotValidator:
    """Runs every rule of a cache entry slot."""

    rules: list[CacheEntrySlotRule]

    def validate(self, item: CacheEntrySlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CacheEntrySlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CacheEntrySlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cache_entry_slot_validator() -> CacheEntrySlotValidator:
    return CacheEntrySlotValidator(
        rules=[CacheEntrySlotVersionRangeRule(min=1000, max=3600), CacheEntrySlotTitleLengthRule(max_length=1000), CacheEntrySlotRowCountRangeRule(min=16, max=80), CacheEntrySlotCodeLengthRule(max_length=3600), CacheEntrySlotCodePrefixRule(prefix="Q"), CacheEntrySlotAllowedTitleRule(allowed=[])],
    )


class CacheEntrySlotStore(Protocol):
    """Keeps cache entry slots by code."""

    def find(self, code: str) -> CacheEntrySlot | None: ...

    def save(self, item: CacheEntrySlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntrySlot]: ...


@dataclass
class MemoryCacheEntrySlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntrySlot]
    order: list[str]

    def find(self, code: str) -> CacheEntrySlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntrySlot) -> None:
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

    def list(self) -> list[CacheEntrySlot]:
        out: list[CacheEntrySlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_slot_store() -> CacheEntrySlotStore:
    return MemoryCacheEntrySlotStore(items={}, order=[])


@dataclass
class CachedCacheEntrySlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntrySlotStore
    entries: dict[str, CacheEntrySlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntrySlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntrySlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntrySlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntrySlot]:
        return self.inner.list()


def new_cached_cache_entry_slot_store(
    inner: MemoryCacheEntrySlotStore,
    ttl: int,
    clock: Clock,
) -> CacheEntrySlotStore:
    return CachedCacheEntrySlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CacheEntrySlotQuery:
    """Selects cache entry slots. Empty fields match all."""

    source: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntrySlot) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntrySlot]) -> list[CacheEntrySlot]:
        matched: list[CacheEntrySlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_slots(store: CacheEntrySlotStore, query: CacheEntrySlotQuery) -> list[CacheEntrySlot]:
    return query.apply(store.list())


class CacheEntrySlotStep(Protocol):
    """One step of the cache entry slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CacheEntrySlot, value: float) -> float: ...


@dataclass
class FlaggedCacheEntrySlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CacheEntrySlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCacheEntrySlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CacheEntrySlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingCacheEntrySlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CacheEntrySlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumCacheEntrySlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CacheEntrySlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CacheEntrySlotEngine:
    """Runs the cache entry slot steps in order and keeps a trace of each."""

    steps: list[CacheEntrySlotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CacheEntrySlot) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CacheEntrySlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_cache_entry_slot_engine(flags: Registry) -> CacheEntrySlotEngine:
    return CacheEntrySlotEngine(
        steps=[FlaggedCacheEntrySlotAdjuster(flags=flags, flag="cache-entry-slot-adaptive", percent=0.8), TieredCacheEntrySlotAdjuster(bounds=[194.0, 5770.0, 9902.0], rates=[0.85, 1.13, 0.82]), RoundingCacheEntrySlotAdjuster(step=0.25), MinimumCacheEntrySlotAdjuster(minimum=41.8)],
        trace=[],
        floor=0.1,
        ceiling=66775.2,
    )


@dataclass
class CacheEntrySlotView:
    """How screens and exports show a cache entry slot."""

    code: str
    title_text: str
    accuracy: str
    version: str
    row_count: str
    source: str
    status_label: str


def to_cache_entry_slot_view(item: CacheEntrySlot) -> CacheEntrySlotView:
    return CacheEntrySlotView(
        code=truncate(item.code, 64),
        title_text=item.title,
        accuracy=format(item.accuracy, ".2f"),
        version=str(item.version),
        row_count=str(item.row_count),
        source=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_cache_entry_slot_views(items: list[CacheEntrySlot]) -> list[CacheEntrySlotView]:
    views: list[CacheEntrySlotView] = []
    for item in items:
        views.append(to_cache_entry_slot_view(item))
    return views


def sum_cache_entry_slot_view(view: CacheEntrySlotView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_version = int(view.version)
    parsed_row_count = int(view.row_count)
    return parsed_accuracy + float(parsed_version) + float(parsed_row_count)


@dataclass
class CacheEntrySlotReport:
    """Totals of cache entry slots by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_cache_entry_slot_report(title: str, items: list[CacheEntrySlot], clock: Clock) -> CacheEntrySlotReport:
    groups: dict[str, list[CacheEntrySlot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CacheEntrySlot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return CacheEntrySlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CacheEntrySlotManager:
    """Moves cache entry slots through their life cycle and keeps a journal of what it did."""

    store: CacheEntrySlotStore
    validator: CacheEntrySlotValidator
    clock: Clock
    journal: list[str]
    engine: CacheEntrySlotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(CacheEntrySlotStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CacheEntrySlotStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry slot {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_cache_entry_slot_manager(
    store: CacheEntrySlotStore,
    clock: Clock,
    flags: Registry,
) -> CacheEntrySlotManager:
    return CacheEntrySlotManager(
        store=store,
        validator=default_cache_entry_slot_validator(),
        clock=clock,
        journal=[],
        engine=default_cache_entry_slot_engine(flags),
    )


def cache_entry_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def probe_cache_entry_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cache-entry-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_seasonal_query_plan_audits_for_slot(items: list[SeasonalQueryPlanAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_cache_entry_slots_from_audit(items: list[SeasonalQueryPlanAudit]) -> list[CacheEntrySlot]:
    out: list[CacheEntrySlot] = []
    for item in items:
        derived = new_cache_entry_slot(item.code + "-copy", item.label())
        out.append(derived)
    return out


def reconcile_cache_entry_slot(item: CacheEntrySlot) -> str:
    return normalize_tiered_query_plan_request_code(item.code)
