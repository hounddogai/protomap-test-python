"""Cache entry profiles: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CacheEntryProfileStatus(StrEnum):
    """Where a cache entry profile is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CacheEntryProfile:
    """The record of a cache entry profile and its current status."""

    code: str
    name: str
    floor_value: float
    ratio: float
    score: float
    amount: float
    created_at: int
    null_ratio: float
    watermark: int
    revision: int
    starts_at: int
    status: CacheEntryProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryProfileStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CacheEntryProfileStatus) -> bool:
        match self.status:
            case CacheEntryProfileStatus.NEW:
                return next_ == CacheEntryProfileStatus.QUEUED or next_ == CacheEntryProfileStatus.FAILED
            case CacheEntryProfileStatus.QUEUED:
                return next_ == CacheEntryProfileStatus.DONE or next_ == CacheEntryProfileStatus.FAILED
            case CacheEntryProfileStatus.RUNNING:
                return next_ == CacheEntryProfileStatus.FAILED
            case CacheEntryProfileStatus.DONE:
                match next_:
                    case CacheEntryProfileStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: CacheEntryProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_exposure(self) -> float:
        return round(self.amount * self.ratio, 2)

    def copy(self) -> CacheEntryProfile:
        return CacheEntryProfile(
            code=self.code,
            name=self.name,
            floor_value=self.floor_value,
            ratio=self.ratio,
            score=self.score,
            amount=self.amount,
            created_at=self.created_at,
            null_ratio=self.null_ratio,
            watermark=self.watermark,
            revision=self.revision,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_cache_entry_profile(code: str, name: str) -> CacheEntryProfile:
    """Starts a cache entry profile in status new."""
    return CacheEntryProfile(
        code=code,
        name=name,
        floor_value=0.0,
        ratio=0.0,
        score=0.0,
        amount=0.0,
        created_at=0,
        null_ratio=0.0,
        watermark=0,
        revision=0,
        starts_at=0,
        status=CacheEntryProfileStatus.NEW,
    )


class CacheEntryProfileRule(Protocol):
    """A rule a cache entry profile must pass. Check returns its problems, or none."""

    def check(self, item: CacheEntryProfile) -> list[str]: ...


@dataclass
class CacheEntryProfileAmountRangeRule:
    min: float
    max: float

    def check(self, item: CacheEntryProfile) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CacheEntryProfileNameLengthRule:
    max_length: int

    def check(self, item: CacheEntryProfile) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryProfileRequiredNameRule:
    message: str

    def check(self, item: CacheEntryProfile) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryProfileAllowedNameRule:
    allowed: list[str]

    def check(self, item: CacheEntryProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is blocked"]
        return []


@dataclass
class CacheEntryProfileRequiredCodeRule:
    message: str

    def check(self, item: CacheEntryProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryProfileCodePrefixRule:
    prefix: str

    def check(self, item: CacheEntryProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CacheEntryProfileValidator:
    """Runs every rule of a cache entry profile."""

    rules: list[CacheEntryProfileRule]

    def validate(self, item: CacheEntryProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CacheEntryProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CacheEntryProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cache_entry_profile_validator() -> CacheEntryProfileValidator:
    return CacheEntryProfileValidator(
        rules=[CacheEntryProfileAmountRangeRule(min=1.7, max=1750.7), CacheEntryProfileNameLengthRule(max_length=32), CacheEntryProfileRequiredNameRule(message="cache entry profile needs an entry"), CacheEntryProfileAllowedNameRule(allowed=["regional", "tiered"]), CacheEntryProfileRequiredCodeRule(message="cache entry profile needs a value"), CacheEntryProfileCodePrefixRule(prefix="Q")],
    )


class CacheEntryProfileStore(Protocol):
    """Keeps cache entry profiles by code."""

    def find(self, code: str) -> CacheEntryProfile | None: ...

    def save(self, item: CacheEntryProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntryProfile]: ...


@dataclass
class MemoryCacheEntryProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntryProfile]
    order: list[str]

    def find(self, code: str) -> CacheEntryProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntryProfile) -> None:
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

    def list(self) -> list[CacheEntryProfile]:
        out: list[CacheEntryProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_profile_store() -> CacheEntryProfileStore:
    return MemoryCacheEntryProfileStore(items={}, order=[])


@dataclass
class CachedCacheEntryProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntryProfileStore
    entries: dict[str, CacheEntryProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntryProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntryProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntryProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntryProfile]:
        return self.inner.list()


def new_cached_cache_entry_profile_store(
    inner: MemoryCacheEntryProfileStore,
    ttl: int,
    clock: Clock,
) -> CacheEntryProfileStore:
    return CachedCacheEntryProfileStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CacheEntryProfileQuery:
    """Selects cache entry profiles. Empty fields match all."""

    name: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntryProfile) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntryProfile]) -> list[CacheEntryProfile]:
        matched: list[CacheEntryProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_profiles(
    store: CacheEntryProfileStore,
    query: CacheEntryProfileQuery,
) -> list[CacheEntryProfile]:
    return query.apply(store.list())


class CacheEntryProfileModifier(Protocol):
    """One step of the cache entry profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CacheEntryProfile, value: float) -> float: ...


@dataclass
class MinimumCacheEntryProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CacheEntryProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredCacheEntryProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CacheEntryProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CacheEntryProfileRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: CacheEntryProfile, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class RoundingCacheEntryProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CacheEntryProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedCacheEntryProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CacheEntryProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CacheEntryProfileEngine:
    """Runs the cache entry profile steps in order and keeps a trace of each."""

    steps: list[CacheEntryProfileModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CacheEntryProfile) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CacheEntryProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_cache_entry_profile_engine(flags: Registry) -> CacheEntryProfileEngine:
    return CacheEntryProfileEngine(
        steps=[MinimumCacheEntryProfileAdjuster(minimum=31.5), TieredCacheEntryProfileAdjuster(bounds=[892.0, 4198.0, 6962.0], rates=[1.06, 0.95, 1.07]), CacheEntryProfileRevisionOffsetAdjuster(weight=0.15), RoundingCacheEntryProfileAdjuster(step=0.1), FlaggedCacheEntryProfileAdjuster(flags=flags, flag="cache-entry-profile-lenient", percent=7.8)],
        trace=[],
        floor=1.8,
        ceiling=27236.8,
    )


@dataclass
class CacheEntryProfileView:
    """How screens and exports show a cache entry profile."""

    code: str
    name: str
    floor_value: str
    ratio_text: str
    score: str
    amount: str
    created_at: str
    null_ratio: str
    watermark_text: str
    revision: str
    starts_at_text: str
    status_label: str


def to_cache_entry_profile_view(item: CacheEntryProfile) -> CacheEntryProfileView:
    return CacheEntryProfileView(
        code=item.code,
        name=truncate(item.name, 80),
        floor_value=format(item.floor_value, ".2f"),
        ratio_text=format(item.ratio, ".2f"),
        score=format(item.score, ".2f"),
        amount=format(item.amount, ".2f"),
        created_at=str(item.created_at),
        null_ratio=format(item.null_ratio, ".2f"),
        watermark_text=str(item.watermark),
        revision=str(item.revision),
        starts_at_text=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_cache_entry_profile_views(items: list[CacheEntryProfile]) -> list[CacheEntryProfileView]:
    views: list[CacheEntryProfileView] = []
    for item in items:
        views.append(to_cache_entry_profile_view(item))
    return views


def sum_cache_entry_profile_view(view: CacheEntryProfileView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_ratio = float(view.ratio_text)
    parsed_score = float(view.score)
    return parsed_floor_value + parsed_ratio + parsed_score


@dataclass
class CacheEntryProfileReport:
    """Totals of cache entry profiles by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_cache_entry_profile_report(
    title: str,
    items: list[CacheEntryProfile],
    clock: Clock,
) -> CacheEntryProfileReport:
    groups: dict[str, list[CacheEntryProfile]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CacheEntryProfile] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return CacheEntryProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CacheEntryProfileCoordinator:
    """Moves cache entry profiles through their life cycle and keeps a journal of what it did."""

    store: CacheEntryProfileStore
    validator: CacheEntryProfileValidator
    clock: Clock
    journal: list[str]
    engine: CacheEntryProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(CacheEntryProfileStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CacheEntryProfileStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry profile {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_cache_entry_profile_coordinator(
    store: CacheEntryProfileStore,
    clock: Clock,
    flags: Registry,
) -> CacheEntryProfileCoordinator:
    return CacheEntryProfileCoordinator(
        store=store,
        validator=default_cache_entry_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_cache_entry_profile_engine(flags),
    )


def cache_entry_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 64074.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 64074.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_cache_entry_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def cache_entry_profile_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_cache_entry_profile(score: float) -> str:
    """Names the band a cache entry profile score falls in."""
    if score < 39.1:
        return "elevated"
    if score < 64.7:
        return "low"
    if score < 67.2:
        return "high"
    if score < 89.6:
        return "ok"
    return "watch"
