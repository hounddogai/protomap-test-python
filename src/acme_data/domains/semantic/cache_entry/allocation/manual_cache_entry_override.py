"""Manual cache entry overrides: the record, its validation rules, stores, calculation, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualCacheEntryOverrideStatus(StrEnum):
    """Where a manual cache entry override is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualCacheEntryOverride:
    """The record of a manual cache entry override and its current status."""

    code: str
    title: str
    attributes: dict[str, str]
    feature_name: str
    expires_at: int
    status: ManualCacheEntryOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualCacheEntryOverrideStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualCacheEntryOverrideStatus) -> bool:
        match self.status:
            case ManualCacheEntryOverrideStatus.OPEN:
                return next_ == ManualCacheEntryOverrideStatus.IN_REVIEW or next_ == ManualCacheEntryOverrideStatus.RESOLVED
            case ManualCacheEntryOverrideStatus.IN_REVIEW:
                return next_ == ManualCacheEntryOverrideStatus.RESOLVED or next_ == ManualCacheEntryOverrideStatus.REOPENED
            case ManualCacheEntryOverrideStatus.RESOLVED:
                return next_ == ManualCacheEntryOverrideStatus.ARCHIVED
            case ManualCacheEntryOverrideStatus.REOPENED:
                return next_ == ManualCacheEntryOverrideStatus.ARCHIVED
        return False

    def move_to(self, next_: ManualCacheEntryOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual cache entry override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'manual cache entry override'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.expires_at)

    def copy(self) -> ManualCacheEntryOverride:
        return ManualCacheEntryOverride(
            code=self.code,
            title=self.title,
            attributes=self.attributes,
            feature_name=self.feature_name,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_cache_entry_override(code: str, title: str) -> ManualCacheEntryOverride:
    """Starts a manual cache entry override in status open."""
    return ManualCacheEntryOverride(
        code=code,
        title=title,
        attributes={},
        feature_name="",
        expires_at=0,
        status=ManualCacheEntryOverrideStatus.OPEN,
    )


class ManualCacheEntryOverrideRule(Protocol):
    """A rule a manual cache entry override must pass. Check returns its problems, or none."""

    def check(self, item: ManualCacheEntryOverride) -> list[str]: ...


@dataclass
class ManualCacheEntryOverrideRequiredTitleRule:
    message: str

    def check(self, item: ManualCacheEntryOverride) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualCacheEntryOverrideFeatureNameLengthRule:
    max_length: int

    def check(self, item: ManualCacheEntryOverride) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualCacheEntryOverrideExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: ManualCacheEntryOverride) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualCacheEntryOverrideAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ManualCacheEntryOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is not allowed"]
        return []


@dataclass
class ManualCacheEntryOverrideValidator:
    """Runs every rule of a manual cache entry override."""

    rules: list[ManualCacheEntryOverrideRule]

    def validate(self, item: ManualCacheEntryOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualCacheEntryOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualCacheEntryOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_cache_entry_override_validator() -> ManualCacheEntryOverrideValidator:
    return ManualCacheEntryOverrideValidator(
        rules=[ManualCacheEntryOverrideRequiredTitleRule(message="manual cache entry override needs a value"), ManualCacheEntryOverrideFeatureNameLengthRule(max_length=3600), ManualCacheEntryOverrideExpiresAtRangeRule(min=16, max=16), ManualCacheEntryOverrideAllowedTitleRule(allowed=["scheduled", "regional"])],
    )


class ManualCacheEntryOverrideStore(Protocol):
    """Keeps manual cache entry overrides by code."""

    def find(self, code: str) -> ManualCacheEntryOverride | None: ...

    def save(self, item: ManualCacheEntryOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualCacheEntryOverride]: ...


@dataclass
class MemoryManualCacheEntryOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualCacheEntryOverride]
    order: list[str]

    def find(self, code: str) -> ManualCacheEntryOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualCacheEntryOverride) -> None:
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

    def list(self) -> list[ManualCacheEntryOverride]:
        out: list[ManualCacheEntryOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_cache_entry_override_store() -> ManualCacheEntryOverrideStore:
    return MemoryManualCacheEntryOverrideStore(items={}, order=[])


@dataclass
class CachedManualCacheEntryOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualCacheEntryOverrideStore
    entries: dict[str, ManualCacheEntryOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualCacheEntryOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualCacheEntryOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualCacheEntryOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualCacheEntryOverride]:
        return self.inner.list()


def new_cached_manual_cache_entry_override_store(
    inner: MemoryManualCacheEntryOverrideStore,
    ttl: int,
    clock: Clock,
) -> ManualCacheEntryOverrideStore:
    return CachedManualCacheEntryOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualCacheEntryOverrideQuery:
    """Selects manual cache entry overrides. Empty fields match all."""

    title: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualCacheEntryOverride) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualCacheEntryOverride]) -> list[ManualCacheEntryOverride]:
        matched: list[ManualCacheEntryOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_cache_entry_overrides(
    store: ManualCacheEntryOverrideStore,
    query: ManualCacheEntryOverrideQuery,
) -> list[ManualCacheEntryOverride]:
    return query.apply(store.list())


class ManualCacheEntryOverrideAdjuster(Protocol):
    """One step of the manual cache entry override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualCacheEntryOverride, value: float) -> float: ...


@dataclass
class RoundingManualCacheEntryOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualCacheEntryOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredManualCacheEntryOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualCacheEntryOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentManualCacheEntryOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualCacheEntryOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedManualCacheEntryOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualCacheEntryOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapManualCacheEntryOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualCacheEntryOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ManualCacheEntryOverrideExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: ManualCacheEntryOverride, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class ManualCacheEntryOverrideEngine:
    """Runs the manual cache entry override steps in order and keeps a trace of each."""

    steps: list[ManualCacheEntryOverrideAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualCacheEntryOverride) -> float:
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

    def evaluate_all(self, items: list[ManualCacheEntryOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_cache_entry_override_engine(flags: Registry) -> ManualCacheEntryOverrideEngine:
    return ManualCacheEntryOverrideEngine(
        steps=[RoundingManualCacheEntryOverrideAdjuster(step=0.5), TieredManualCacheEntryOverrideAdjuster(bounds=[2295.0, 3192.0, 3493.0, 9191.0], rates=[0.91, 1.14, 0.84, 0.91]), PercentManualCacheEntryOverrideAdjuster(percent=17.7), FlaggedManualCacheEntryOverrideAdjuster(flags=flags, flag="manual-cache-entry-override-seasonal", percent=5.8), CapManualCacheEntryOverrideAdjuster(cap=14466.0), ManualCacheEntryOverrideExpiresAtOffsetAdjuster(weight=0.89)],
        trace=[],
        floor=2.8,
        ceiling=72052.1,
    )


@dataclass
class ManualCacheEntryOverrideReport:
    """Totals of manual cache entry overrides by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_manual_cache_entry_override_report(
    title: str,
    items: list[ManualCacheEntryOverride],
    clock: Clock,
) -> ManualCacheEntryOverrideReport:
    groups: dict[str, list[ManualCacheEntryOverride]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualCacheEntryOverride] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ManualCacheEntryOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualCacheEntryOverrideManager:
    """Moves manual cache entry overrides through their life cycle and keeps a journal of what it did."""

    store: ManualCacheEntryOverrideStore
    validator: ManualCacheEntryOverrideValidator
    clock: Clock
    journal: list[str]
    engine: ManualCacheEntryOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual cache entry override {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualCacheEntryOverrideStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual cache entry override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualCacheEntryOverrideStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual cache entry override {code} not found")
        result = self.engine.compute(item)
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


def new_manual_cache_entry_override_manager(
    store: ManualCacheEntryOverrideStore,
    clock: Clock,
    flags: Registry,
) -> ManualCacheEntryOverrideManager:
    return ManualCacheEntryOverrideManager(
        store=store,
        validator=default_manual_cache_entry_override_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_cache_entry_override_engine(flags),
    )


def normalize_manual_cache_entry_override_code(code: str) -> str:
    """Puts a manual cache entry override code in its canonical MCEO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MCEO-"):
        return clean
    return f"MCEO-{clean.replace(' ', '-')}"


def manual_cache_entry_override_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
