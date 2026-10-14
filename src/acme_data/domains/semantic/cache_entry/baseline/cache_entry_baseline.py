"""Cache entry baselines: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CacheEntryBaselineStatus(StrEnum):
    """Where a cache entry baseline is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CacheEntryBaseline:
    """One cache entry baseline, with what the planners need to act on it."""

    code: str
    name: str
    description: str
    freshness_hours: int
    created_at: int
    channel: str
    ends_at: int
    active: bool
    summary: str
    external_ref: str
    status: CacheEntryBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryBaselineStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CacheEntryBaselineStatus) -> bool:
        match self.status:
            case CacheEntryBaselineStatus.DRAFT:
                match next_:
                    case CacheEntryBaselineStatus.PENDING | CacheEntryBaselineStatus.SUSPENDED:
                        return True
                return False
            case CacheEntryBaselineStatus.PENDING:
                return next_ == CacheEntryBaselineStatus.SUSPENDED
            case CacheEntryBaselineStatus.ACTIVE:
                return next_ == CacheEntryBaselineStatus.SUSPENDED or next_ == CacheEntryBaselineStatus.CLOSED
            case CacheEntryBaselineStatus.SUSPENDED:
                return next_ == CacheEntryBaselineStatus.CLOSED
        return False

    def move_to(self, next_: CacheEntryBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_total(self) -> float:
        return round(float(self.created_at) + float(self.freshness_hours), 2)

    def copy(self) -> CacheEntryBaseline:
        return CacheEntryBaseline(
            code=self.code,
            name=self.name,
            description=self.description,
            freshness_hours=self.freshness_hours,
            created_at=self.created_at,
            channel=self.channel,
            ends_at=self.ends_at,
            active=self.active,
            summary=self.summary,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_cache_entry_baseline(code: str, name: str) -> CacheEntryBaseline:
    """Starts a cache entry baseline in status draft."""
    return CacheEntryBaseline(
        code=code,
        name=name,
        description="",
        freshness_hours=0,
        created_at=0,
        channel="",
        ends_at=0,
        active=False,
        summary="",
        external_ref="",
        status=CacheEntryBaselineStatus.DRAFT,
    )


class CacheEntryBaselineRule(Protocol):
    """A rule a cache entry baseline must pass. Check returns its problems, or none."""

    def check(self, item: CacheEntryBaseline) -> list[str]: ...


@dataclass
class CacheEntryBaselineEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: CacheEntryBaseline) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CacheEntryBaselineChannelLengthRule:
    max_length: int

    def check(self, item: CacheEntryBaseline) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryBaselineNameLengthRule:
    max_length: int

    def check(self, item: CacheEntryBaseline) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryBaselineRequiredDescriptionRule:
    message: str

    def check(self, item: CacheEntryBaseline) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryBaselineValidator:
    """Runs every rule of a cache entry baseline."""

    rules: list[CacheEntryBaselineRule]

    def validate(self, item: CacheEntryBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CacheEntryBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CacheEntryBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cache_entry_baseline_validator() -> CacheEntryBaselineValidator:
    return CacheEntryBaselineValidator(
        rules=[CacheEntryBaselineEndsAtRangeRule(min=80, max=86400), CacheEntryBaselineChannelLengthRule(max_length=3600), CacheEntryBaselineNameLengthRule(max_length=80), CacheEntryBaselineRequiredDescriptionRule(message="cache entry baseline needs an entry")],
    )


class CacheEntryBaselineStore(Protocol):
    """Keeps cache entry baselines by code."""

    def find(self, code: str) -> CacheEntryBaseline | None: ...

    def save(self, item: CacheEntryBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntryBaseline]: ...


@dataclass
class MemoryCacheEntryBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntryBaseline]
    order: list[str]

    def find(self, code: str) -> CacheEntryBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntryBaseline) -> None:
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

    def list(self) -> list[CacheEntryBaseline]:
        out: list[CacheEntryBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_baseline_store() -> CacheEntryBaselineStore:
    return MemoryCacheEntryBaselineStore(items={}, order=[])


@dataclass
class CachedCacheEntryBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntryBaselineStore
    entries: dict[str, CacheEntryBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntryBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntryBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntryBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntryBaseline]:
        return self.inner.list()


def new_cached_cache_entry_baseline_store(
    inner: MemoryCacheEntryBaselineStore,
    ttl: int,
    clock: Clock,
) -> CacheEntryBaselineStore:
    return CachedCacheEntryBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CacheEntryBaselineQuery:
    """Selects cache entry baselines. Empty fields match all."""

    channel: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntryBaseline) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntryBaseline]) -> list[CacheEntryBaseline]:
        matched: list[CacheEntryBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_baselines(
    store: CacheEntryBaselineStore,
    query: CacheEntryBaselineQuery,
) -> list[CacheEntryBaseline]:
    return query.apply(store.list())


class CacheEntryBaselineFactor(Protocol):
    """One step of the cache entry baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CacheEntryBaseline, value: float) -> float: ...


@dataclass
class ChannelCacheEntryBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: CacheEntryBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapCacheEntryBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CacheEntryBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentCacheEntryBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CacheEntryBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCacheEntryBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CacheEntryBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredCacheEntryBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CacheEntryBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CacheEntryBaselineEngine:
    """Runs the cache entry baseline steps in order and keeps a trace of each."""

    steps: list[CacheEntryBaselineFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CacheEntryBaseline) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CacheEntryBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_cache_entry_baseline_engine() -> CacheEntryBaselineEngine:
    return CacheEntryBaselineEngine(
        steps=[ChannelCacheEntryBaselineAdjuster(factors={"east": 1.21, "west": 1.14}), CapCacheEntryBaselineAdjuster(cap=11320.0), PercentCacheEntryBaselineAdjuster(percent=23.8), MinimumCacheEntryBaselineAdjuster(minimum=45.4), TieredCacheEntryBaselineAdjuster(bounds=[4156.0, 5183.0, 8716.0], rates=[0.98, 0.98, 1.13])],
        trace=[],
        floor=1.7,
        ceiling=51803.0,
    )


@dataclass
class CacheEntryBaselineReport:
    """Totals of cache entry baselines by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_cache_entry_baseline_report(
    title: str,
    items: list[CacheEntryBaseline],
    clock: Clock,
) -> CacheEntryBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return CacheEntryBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CacheEntryBaselineWorkflow:
    """Moves cache entry baselines through their life cycle and keeps a journal of what it did."""

    store: CacheEntryBaselineStore
    validator: CacheEntryBaselineValidator
    clock: Clock
    journal: list[str]
    engine: CacheEntryBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(CacheEntryBaselineStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CacheEntryBaselineStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry baseline {code} not found")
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


def new_cache_entry_baseline_workflow(store: CacheEntryBaselineStore, clock: Clock) -> CacheEntryBaselineWorkflow:
    return CacheEntryBaselineWorkflow(
        store=store,
        validator=default_cache_entry_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_cache_entry_baseline_engine(),
    )


def cache_entry_baseline_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def probe_cache_entry_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cache-entry-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def cache_entry_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.29
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
