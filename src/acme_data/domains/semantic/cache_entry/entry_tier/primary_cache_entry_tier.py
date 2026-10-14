"""Primary cache entry tiers: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryCacheEntryTierStatus(StrEnum):
    """Where a primary cache entry tier is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PrimaryCacheEntryTier:
    """The record of a primary cache entry tier and its current status."""

    code: str
    label: str
    cost: float
    name: str
    feature_name: str
    row_count: int
    status: PrimaryCacheEntryTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryCacheEntryTierStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryCacheEntryTierStatus) -> bool:
        match self.status:
            case PrimaryCacheEntryTierStatus.REQUESTED:
                match next_:
                    case PrimaryCacheEntryTierStatus.EXPIRED:
                        return True
                return False
            case PrimaryCacheEntryTierStatus.GRANTED:
                return next_ == PrimaryCacheEntryTierStatus.REVOKED
            case PrimaryCacheEntryTierStatus.REVOKED:
                return next_ == PrimaryCacheEntryTierStatus.EXPIRED
        return False

    def move_to(self, next_: PrimaryCacheEntryTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary cache entry tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_volume(self) -> float:
        return round(self.cost + float(self.row_count), 2)

    def copy(self) -> PrimaryCacheEntryTier:
        return PrimaryCacheEntryTier(
            code=self.code,
            label=self.label,
            cost=self.cost,
            name=self.name,
            feature_name=self.feature_name,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_cache_entry_tier(code: str, label: str) -> PrimaryCacheEntryTier:
    """Starts a primary cache entry tier in status requested."""
    return PrimaryCacheEntryTier(
        code=code,
        label=label,
        cost=0.0,
        name="",
        feature_name="",
        row_count=0,
        status=PrimaryCacheEntryTierStatus.REQUESTED,
    )


class PrimaryCacheEntryTierRule(Protocol):
    """A rule a primary cache entry tier must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryCacheEntryTier) -> list[str]: ...


@dataclass
class PrimaryCacheEntryTierFeatureNameLengthRule:
    max_length: int

    def check(self, item: PrimaryCacheEntryTier) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryCacheEntryTierRowCountRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryCacheEntryTier) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryCacheEntryTierRequiredNameRule:
    message: str

    def check(self, item: PrimaryCacheEntryTier) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryCacheEntryTierRequiredCodeRule:
    message: str

    def check(self, item: PrimaryCacheEntryTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryCacheEntryTierCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryCacheEntryTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryCacheEntryTierAllowedLabelRule:
    allowed: list[str]

    def check(self, item: PrimaryCacheEntryTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is unknown"]
        return []


@dataclass
class PrimaryCacheEntryTierValidator:
    """Runs every rule of a primary cache entry tier."""

    rules: list[PrimaryCacheEntryTierRule]

    def validate(self, item: PrimaryCacheEntryTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryCacheEntryTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryCacheEntryTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_cache_entry_tier_validator() -> PrimaryCacheEntryTierValidator:
    return PrimaryCacheEntryTierValidator(
        rules=[PrimaryCacheEntryTierFeatureNameLengthRule(max_length=1000), PrimaryCacheEntryTierRowCountRangeRule(min=32, max=1000), PrimaryCacheEntryTierRequiredNameRule(message="primary cache entry tier needs this field"), PrimaryCacheEntryTierRequiredCodeRule(message="primary cache entry tier needs a value"), PrimaryCacheEntryTierCodePrefixRule(prefix="Q"), PrimaryCacheEntryTierAllowedLabelRule(allowed=[])],
    )


class PrimaryCacheEntryTierStore(Protocol):
    """Keeps primary cache entry tiers by code."""

    def find(self, code: str) -> PrimaryCacheEntryTier | None: ...

    def save(self, item: PrimaryCacheEntryTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryCacheEntryTier]: ...


@dataclass
class MemoryPrimaryCacheEntryTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryCacheEntryTier]
    order: list[str]

    def find(self, code: str) -> PrimaryCacheEntryTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryCacheEntryTier) -> None:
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

    def list(self) -> list[PrimaryCacheEntryTier]:
        out: list[PrimaryCacheEntryTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_cache_entry_tier_store() -> PrimaryCacheEntryTierStore:
    return MemoryPrimaryCacheEntryTierStore(items={}, order=[])


@dataclass
class CachedPrimaryCacheEntryTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryCacheEntryTierStore
    entries: dict[str, PrimaryCacheEntryTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryCacheEntryTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryCacheEntryTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryCacheEntryTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryCacheEntryTier]:
        return self.inner.list()


def new_cached_primary_cache_entry_tier_store(
    inner: MemoryPrimaryCacheEntryTierStore,
    ttl: int,
    clock: Clock,
) -> PrimaryCacheEntryTierStore:
    return CachedPrimaryCacheEntryTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryCacheEntryTierQuery:
    """Selects primary cache entry tiers. Empty fields match all."""

    label: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryCacheEntryTier) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryCacheEntryTier]) -> list[PrimaryCacheEntryTier]:
        matched: list[PrimaryCacheEntryTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_cache_entry_tiers(
    store: PrimaryCacheEntryTierStore,
    query: PrimaryCacheEntryTierQuery,
) -> list[PrimaryCacheEntryTier]:
    return query.apply(store.list())


class PrimaryCacheEntryTierModifier(Protocol):
    """One step of the primary cache entry tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryCacheEntryTier, value: float) -> float: ...


@dataclass
class FlaggedPrimaryCacheEntryTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryCacheEntryTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentPrimaryCacheEntryTierAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryCacheEntryTier, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPrimaryCacheEntryTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryCacheEntryTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPrimaryCacheEntryTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryCacheEntryTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryCacheEntryTierEngine:
    """Runs the primary cache entry tier steps in order and keeps a trace of each."""

    steps: list[PrimaryCacheEntryTierModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PrimaryCacheEntryTier) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryCacheEntryTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_primary_cache_entry_tier_engine(flags: Registry) -> PrimaryCacheEntryTierEngine:
    return PrimaryCacheEntryTierEngine(
        steps=[FlaggedPrimaryCacheEntryTierAdjuster(flags=flags, flag="primary-cache-entry-tier-default", percent=-3.1), PercentPrimaryCacheEntryTierAdjuster(percent=-6.5), TieredPrimaryCacheEntryTierAdjuster(bounds=[3029.0, 8920.0], rates=[1.09, 0.82]), RoundingPrimaryCacheEntryTierAdjuster(step=0.1)],
        trace=[],
        floor=4.0,
        ceiling=37094.1,
    )


@dataclass
class PrimaryCacheEntryTierReport:
    """Totals of primary cache entry tiers by label."""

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


def build_primary_cache_entry_tier_report(
    title: str,
    items: list[PrimaryCacheEntryTier],
    clock: Clock,
) -> PrimaryCacheEntryTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryCacheEntryTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_cache_entry_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def merge_primary_cache_entry_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_cache_entry_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 45412.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 45412.0:
            break
        spent += amount
        accepted += 1
    return accepted
