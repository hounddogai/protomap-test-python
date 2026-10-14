"""Cache entry preferences: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.schedule.rolling_dimension_schedule import (
    rolling_dimension_schedule_bucket,
)
from acme_data.domains.semantic.dimension.schedule.seasonal_dimension_score import SeasonalDimensionScore
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CacheEntryPreferenceStatus(StrEnum):
    """Where a cache entry preference is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CacheEntryPreference:
    """A cache entry preference as the cache entry team keeps it."""

    code: str
    label: str
    expires_at: int
    name: str
    partition: str
    feature_name: str
    window_days: int
    status: CacheEntryPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryPreferenceStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CacheEntryPreferenceStatus) -> bool:
        match self.status:
            case CacheEntryPreferenceStatus.IDLE:
                match next_:
                    case CacheEntryPreferenceStatus.DRAINING:
                        return True
                return False
            case CacheEntryPreferenceStatus.WARMING:
                match next_:
                    case CacheEntryPreferenceStatus.DRAINING | CacheEntryPreferenceStatus.STOPPED:
                        return True
                return False
            case CacheEntryPreferenceStatus.READY:
                match next_:
                    case CacheEntryPreferenceStatus.STOPPED:
                        return True
                return False
            case CacheEntryPreferenceStatus.DRAINING:
                match next_:
                    case CacheEntryPreferenceStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: CacheEntryPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_load(self) -> float:
        return round(float(self.expires_at) + float(self.window_days), 2)

    def copy(self) -> CacheEntryPreference:
        return CacheEntryPreference(
            code=self.code,
            label=self.label,
            expires_at=self.expires_at,
            name=self.name,
            partition=self.partition,
            feature_name=self.feature_name,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_cache_entry_preference(code: str, label: str) -> CacheEntryPreference:
    """Starts a cache entry preference in status idle."""
    return CacheEntryPreference(
        code=code,
        label=label,
        expires_at=0,
        name="",
        partition="",
        feature_name="",
        window_days=0,
        status=CacheEntryPreferenceStatus.IDLE,
    )


class CacheEntryPreferenceRule(Protocol):
    """A rule a cache entry preference must pass. Check returns its problems, or none."""

    def check(self, item: CacheEntryPreference) -> list[str]: ...


@dataclass
class CacheEntryPreferenceRequiredLabelRule:
    message: str

    def check(self, item: CacheEntryPreference) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryPreferenceWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: CacheEntryPreference) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CacheEntryPreferenceRequiredPartitionRule:
    message: str

    def check(self, item: CacheEntryPreference) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryPreferenceRequiredNameRule:
    message: str

    def check(self, item: CacheEntryPreference) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryPreferencePartitionLengthRule:
    max_length: int

    def check(self, item: CacheEntryPreference) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryPreferenceValidator:
    """Runs every rule of a cache entry preference."""

    rules: list[CacheEntryPreferenceRule]

    def validate(self, item: CacheEntryPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CacheEntryPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CacheEntryPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cache_entry_preference_validator() -> CacheEntryPreferenceValidator:
    return CacheEntryPreferenceValidator(
        rules=[CacheEntryPreferenceRequiredLabelRule(message="cache entry preference needs a value"), CacheEntryPreferenceWindowDaysRangeRule(min=32, max=3600), CacheEntryPreferenceRequiredPartitionRule(message="cache entry preference needs this field"), CacheEntryPreferenceRequiredNameRule(message="cache entry preference needs an entry"), CacheEntryPreferencePartitionLengthRule(max_length=255)],
    )


class CacheEntryPreferenceStore(Protocol):
    """Keeps cache entry preferences by code."""

    def find(self, code: str) -> CacheEntryPreference | None: ...

    def save(self, item: CacheEntryPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntryPreference]: ...


@dataclass
class MemoryCacheEntryPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntryPreference]
    order: list[str]

    def find(self, code: str) -> CacheEntryPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntryPreference) -> None:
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

    def list(self) -> list[CacheEntryPreference]:
        out: list[CacheEntryPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_preference_store() -> CacheEntryPreferenceStore:
    return MemoryCacheEntryPreferenceStore(items={}, order=[])


@dataclass
class CachedCacheEntryPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntryPreferenceStore
    entries: dict[str, CacheEntryPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntryPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntryPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntryPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntryPreference]:
        return self.inner.list()


def new_cached_cache_entry_preference_store(
    inner: MemoryCacheEntryPreferenceStore,
    ttl: int,
    clock: Clock,
) -> CacheEntryPreferenceStore:
    return CachedCacheEntryPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CacheEntryPreferenceQuery:
    """Selects cache entry preferences. Empty fields match all."""

    label: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntryPreference) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntryPreference]) -> list[CacheEntryPreference]:
        matched: list[CacheEntryPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_preferences(
    store: CacheEntryPreferenceStore,
    query: CacheEntryPreferenceQuery,
) -> list[CacheEntryPreference]:
    return query.apply(store.list())


class CacheEntryPreferenceStep(Protocol):
    """One step of the cache entry preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CacheEntryPreference, value: float) -> float: ...


@dataclass
class LabelCacheEntryPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: CacheEntryPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumCacheEntryPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CacheEntryPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentCacheEntryPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CacheEntryPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CacheEntryPreferenceWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: CacheEntryPreference, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class FlaggedCacheEntryPreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CacheEntryPreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapCacheEntryPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CacheEntryPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CacheEntryPreferenceEngine:
    """Runs the cache entry preference steps in order and keeps a trace of each."""

    steps: list[CacheEntryPreferenceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CacheEntryPreference) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CacheEntryPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_cache_entry_preference_engine(flags: Registry) -> CacheEntryPreferenceEngine:
    return CacheEntryPreferenceEngine(
        steps=[LabelCacheEntryPreferenceAdjuster(factors={"retail": 0.91, "west": 0.99}), MinimumCacheEntryPreferenceAdjuster(minimum=40.1), PercentCacheEntryPreferenceAdjuster(percent=-13.2), CacheEntryPreferenceWindowDaysOffsetAdjuster(weight=0.47), FlaggedCacheEntryPreferenceAdjuster(flags=flags, flag="cache-entry-preference-capped", percent=-0.3), CapCacheEntryPreferenceAdjuster(cap=4829.0)],
        trace=[],
        floor=4.9,
        ceiling=29028.5,
    )


@dataclass
class CacheEntryPreferenceView:
    """How screens and exports show a cache entry preference."""

    code_text: str
    label: str
    expires_at: str
    name: str
    partition_text: str
    feature_name: str
    window_days: str
    status_label: str


def to_cache_entry_preference_view(item: CacheEntryPreference) -> CacheEntryPreferenceView:
    return CacheEntryPreferenceView(
        code_text=item.code,
        label=item.label,
        expires_at=str(item.expires_at),
        name=item.name,
        partition_text=item.partition,
        feature_name=item.feature_name,
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_cache_entry_preference_views(items: list[CacheEntryPreference]) -> list[CacheEntryPreferenceView]:
    views: list[CacheEntryPreferenceView] = []
    for item in items:
        views.append(to_cache_entry_preference_view(item))
    return views


def sum_cache_entry_preference_view(view: CacheEntryPreferenceView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_window_days = int(view.window_days)
    return float(parsed_expires_at) + float(parsed_window_days)


@dataclass
class CacheEntryPreferenceReport:
    """Totals of cache entry preferences by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_cache_entry_preference_report(
    title: str,
    items: list[CacheEntryPreference],
    clock: Clock,
) -> CacheEntryPreferenceReport:
    groups: dict[str, list[CacheEntryPreference]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CacheEntryPreference] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return CacheEntryPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CacheEntryPreferenceService:
    """Moves cache entry preferences through their life cycle and keeps a journal of what it did."""

    store: CacheEntryPreferenceStore
    validator: CacheEntryPreferenceValidator
    clock: Clock
    journal: list[str]
    engine: CacheEntryPreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(CacheEntryPreferenceStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CacheEntryPreferenceStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry preference {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_cache_entry_preference_service(
    store: CacheEntryPreferenceStore,
    clock: Clock,
    flags: Registry,
) -> CacheEntryPreferenceService:
    return CacheEntryPreferenceService(
        store=store,
        validator=default_cache_entry_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_cache_entry_preference_engine(flags),
    )


def cache_entry_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 41028.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 41028.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_cache_entry_preference_code(code: str) -> str:
    """Puts a cache entry preference code in its canonical CEP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CEP-"):
        return clean
    return f"CEP-{clean.replace(' ', '-')}"


def summarize_seasonal_dimension_scores_for_preference(items: list[SeasonalDimensionScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_cache_entry_preferences_from_score(items: list[SeasonalDimensionScore]) -> list[CacheEntryPreference]:
    out: list[CacheEntryPreference] = []
    for item in items:
        derived = new_cache_entry_preference(item.code + "-next", item.label())
        out.append(derived)
    return out


def normalize_cache_entry_preference(item: CacheEntryPreference) -> str:
    return rolling_dimension_schedule_bucket(item.projected_load())
