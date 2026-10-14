"""Cache entry tiers: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.forecast.measure_forecast import measure_forecast_bucket
from acme_data.domains.semantic.measure.forecast.measure_window import MeasureWindow
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CacheEntryTierStatus(StrEnum):
    """Where a cache entry tier is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CacheEntryTier:
    """A cache entry tier as the cache entry team keeps it."""

    code: str
    title: str
    pinned: bool
    duration_minutes: int
    country: str
    status: CacheEntryTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryTierStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CacheEntryTierStatus) -> bool:
        match self.status:
            case CacheEntryTierStatus.DRAFT:
                return next_ == CacheEntryTierStatus.PENDING or next_ == CacheEntryTierStatus.SUSPENDED
            case CacheEntryTierStatus.PENDING:
                return next_ == CacheEntryTierStatus.ACTIVE or next_ == CacheEntryTierStatus.SUSPENDED
            case CacheEntryTierStatus.ACTIVE:
                match next_:
                    case CacheEntryTierStatus.SUSPENDED | CacheEntryTierStatus.CLOSED:
                        return True
                return False
            case CacheEntryTierStatus.SUSPENDED:
                match next_:
                    case CacheEntryTierStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: CacheEntryTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'cache entry tier'} {self.code}"

    def measured_value(self) -> float:
        return float(self.duration_minutes)

    def copy(self) -> CacheEntryTier:
        return CacheEntryTier(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            duration_minutes=self.duration_minutes,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_cache_entry_tier(code: str, title: str) -> CacheEntryTier:
    """Starts a cache entry tier in status draft."""
    return CacheEntryTier(
        code=code,
        title=title,
        pinned=False,
        duration_minutes=0,
        country="",
        status=CacheEntryTierStatus.DRAFT,
    )


class CacheEntryTierRule(Protocol):
    """A rule a cache entry tier must pass. Check returns its problems, or none."""

    def check(self, item: CacheEntryTier) -> list[str]: ...


@dataclass
class CacheEntryTierPinnedGuardRule:
    limit: int

    def check(self, item: CacheEntryTier) -> list[str]:
        if item.pinned and item.duration_minutes > self.limit:
            return [f"duration minutes {item.duration_minutes} exceeds {self.limit} while pinned"]
        return []


@dataclass
class CacheEntryTierRequiredCountryRule:
    message: str

    def check(self, item: CacheEntryTier) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryTierRequiredTitleRule:
    message: str

    def check(self, item: CacheEntryTier) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryTierDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: CacheEntryTier) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CacheEntryTierTitleLengthRule:
    max_length: int

    def check(self, item: CacheEntryTier) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryTierValidator:
    """Runs every rule of a cache entry tier."""

    rules: list[CacheEntryTierRule]

    def validate(self, item: CacheEntryTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CacheEntryTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CacheEntryTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cache_entry_tier_validator() -> CacheEntryTierValidator:
    return CacheEntryTierValidator(
        rules=[CacheEntryTierPinnedGuardRule(limit=255), CacheEntryTierRequiredCountryRule(message="cache entry tier needs an entry"), CacheEntryTierRequiredTitleRule(message="cache entry tier needs a value"), CacheEntryTierDurationMinutesRangeRule(min=16, max=80), CacheEntryTierTitleLengthRule(max_length=16)],
    )


class CacheEntryTierStore(Protocol):
    """Keeps cache entry tiers by code."""

    def find(self, code: str) -> CacheEntryTier | None: ...

    def save(self, item: CacheEntryTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntryTier]: ...


@dataclass
class MemoryCacheEntryTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntryTier]
    order: list[str]

    def find(self, code: str) -> CacheEntryTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntryTier) -> None:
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

    def list(self) -> list[CacheEntryTier]:
        out: list[CacheEntryTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_tier_store() -> CacheEntryTierStore:
    return MemoryCacheEntryTierStore(items={}, order=[])


@dataclass
class CachedCacheEntryTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntryTierStore
    entries: dict[str, CacheEntryTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntryTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntryTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntryTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntryTier]:
        return self.inner.list()


def new_cached_cache_entry_tier_store(
    inner: MemoryCacheEntryTierStore,
    ttl: int,
    clock: Clock,
) -> CacheEntryTierStore:
    return CachedCacheEntryTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CacheEntryTierQuery:
    """Selects cache entry tiers. Empty fields match all."""

    country: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntryTier) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntryTier]) -> list[CacheEntryTier]:
        matched: list[CacheEntryTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_tiers(store: CacheEntryTierStore, query: CacheEntryTierQuery) -> list[CacheEntryTier]:
    return query.apply(store.list())


class CacheEntryTierFactor(Protocol):
    """One step of the cache entry tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CacheEntryTier, value: float) -> float: ...


@dataclass
class PercentCacheEntryTierAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CacheEntryTier, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapCacheEntryTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CacheEntryTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingCacheEntryTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CacheEntryTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CacheEntryTierDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: CacheEntryTier, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class CacheEntryTierEngine:
    """Runs the cache entry tier steps in order and keeps a trace of each."""

    steps: list[CacheEntryTierFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CacheEntryTier) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[CacheEntryTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_cache_entry_tier_engine() -> CacheEntryTierEngine:
    return CacheEntryTierEngine(
        steps=[PercentCacheEntryTierAdjuster(percent=-21.8), CapCacheEntryTierAdjuster(cap=25862.0), RoundingCacheEntryTierAdjuster(step=5.0), CacheEntryTierDurationMinutesOffsetAdjuster(weight=1.35)],
        trace=[],
        floor=3.0,
        ceiling=61377.5,
    )


@dataclass
class CacheEntryTierView:
    """How screens and exports show a cache entry tier."""

    code_text: str
    title_text: str
    pinned_text: str
    duration_minutes: str
    country: str
    status_label: str


def to_cache_entry_tier_view(item: CacheEntryTier) -> CacheEntryTierView:
    return CacheEntryTierView(
        code_text=item.code,
        title_text=item.title,
        pinned_text=f"{item.pinned}",
        duration_minutes=str(item.duration_minutes),
        country=truncate(item.country, 80),
        status_label=f"{item.status}".upper(),
    )


def to_cache_entry_tier_views(items: list[CacheEntryTier]) -> list[CacheEntryTierView]:
    views: list[CacheEntryTierView] = []
    for item in items:
        views.append(to_cache_entry_tier_view(item))
    return views


def sum_cache_entry_tier_view(view: CacheEntryTierView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_duration_minutes)


@dataclass
class CacheEntryTierReport:
    """Totals of cache entry tiers by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_cache_entry_tier_report(title: str, items: list[CacheEntryTier], clock: Clock) -> CacheEntryTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return CacheEntryTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CacheEntryTierCoordinator:
    """Moves cache entry tiers through their life cycle and keeps a journal of what it did."""

    store: CacheEntryTierStore
    validator: CacheEntryTierValidator
    clock: Clock
    journal: list[str]
    engine: CacheEntryTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(CacheEntryTierStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CacheEntryTierStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry tier {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_cache_entry_tier_coordinator(store: CacheEntryTierStore, clock: Clock) -> CacheEntryTierCoordinator:
    return CacheEntryTierCoordinator(
        store=store,
        validator=default_cache_entry_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_cache_entry_tier_engine(),
    )


def cache_entry_tier_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_cache_entry_tier(score: float) -> str:
    """Names the band a cache entry tier score falls in."""
    if score < 2.2:
        return "high"
    if score < 38.4:
        return "ok"
    if score < 91.1:
        return "critical"
    return "medium"


def summarize_measure_windows_for_tier(items: list[MeasureWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_cache_entry_tiers_from_window(items: list[MeasureWindow]) -> list[CacheEntryTier]:
    out: list[CacheEntryTier] = []
    for item in items:
        derived = new_cache_entry_tier(item.code + "-plan", item.label())
        out.append(derived)
    return out


def merge_cache_entry_tier(item: CacheEntryTier) -> str:
    return measure_forecast_bucket(item.measured_value())
