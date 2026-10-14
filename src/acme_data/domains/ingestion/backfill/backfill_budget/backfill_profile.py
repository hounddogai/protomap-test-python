"""Backfill profiles: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BackfillProfileStatus(StrEnum):
    """Where a backfill profile is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BackfillProfile:
    """One backfill profile, with what the planners need to act on it."""

    code: str
    title: str
    country: str
    region: str
    rate: float
    segment: str
    row_count: int
    updated_at: int
    pinned: bool
    reviewer: str
    status: BackfillProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillProfileStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BackfillProfileStatus) -> bool:
        match self.status:
            case BackfillProfileStatus.IDLE:
                return next_ == BackfillProfileStatus.WARMING
            case BackfillProfileStatus.WARMING:
                match next_:
                    case BackfillProfileStatus.READY:
                        return True
                return False
            case BackfillProfileStatus.READY:
                return next_ == BackfillProfileStatus.DRAINING or next_ == BackfillProfileStatus.STOPPED
            case BackfillProfileStatus.DRAINING:
                match next_:
                    case BackfillProfileStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: BackfillProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_total(self) -> float:
        return round(float(self.updated_at) - self.rate, 2)

    def copy(self) -> BackfillProfile:
        return BackfillProfile(
            code=self.code,
            title=self.title,
            country=self.country,
            region=self.region,
            rate=self.rate,
            segment=self.segment,
            row_count=self.row_count,
            updated_at=self.updated_at,
            pinned=self.pinned,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_backfill_profile(code: str, title: str) -> BackfillProfile:
    """Starts a backfill profile in status idle."""
    return BackfillProfile(
        code=code,
        title=title,
        country="",
        region="",
        rate=0.0,
        segment="",
        row_count=0,
        updated_at=0,
        pinned=False,
        reviewer="",
        status=BackfillProfileStatus.IDLE,
    )


class BackfillProfileRule(Protocol):
    """A rule a backfill profile must pass. Check returns its problems, or none."""

    def check(self, item: BackfillProfile) -> list[str]: ...


@dataclass
class BackfillProfileRequiredTitleRule:
    message: str

    def check(self, item: BackfillProfile) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillProfileCodeLengthRule:
    max_length: int

    def check(self, item: BackfillProfile) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillProfileRowCountRangeRule:
    min: int
    max: int

    def check(self, item: BackfillProfile) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BackfillProfileRequiredCodeRule:
    message: str

    def check(self, item: BackfillProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillProfileCountryLengthRule:
    max_length: int

    def check(self, item: BackfillProfile) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillProfileUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: BackfillProfile) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BackfillProfileValidator:
    """Runs every rule of a backfill profile."""

    rules: list[BackfillProfileRule]

    def validate(self, item: BackfillProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BackfillProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BackfillProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_backfill_profile_validator() -> BackfillProfileValidator:
    return BackfillProfileValidator(
        rules=[BackfillProfileRequiredTitleRule(message="backfill profile needs a value"), BackfillProfileCodeLengthRule(max_length=86400), BackfillProfileRowCountRangeRule(min=32, max=1000), BackfillProfileRequiredCodeRule(message="backfill profile needs this field"), BackfillProfileCountryLengthRule(max_length=1000), BackfillProfileUpdatedAtRangeRule(min=1000, max=86400)],
    )


class BackfillProfileStore(Protocol):
    """Keeps backfill profiles by code."""

    def find(self, code: str) -> BackfillProfile | None: ...

    def save(self, item: BackfillProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BackfillProfile]: ...


@dataclass
class MemoryBackfillProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BackfillProfile]
    order: list[str]

    def find(self, code: str) -> BackfillProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BackfillProfile) -> None:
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

    def list(self) -> list[BackfillProfile]:
        out: list[BackfillProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_backfill_profile_store() -> BackfillProfileStore:
    return MemoryBackfillProfileStore(items={}, order=[])


@dataclass
class CachedBackfillProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBackfillProfileStore
    entries: dict[str, BackfillProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BackfillProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BackfillProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BackfillProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BackfillProfile]:
        return self.inner.list()


def new_cached_backfill_profile_store(
    inner: MemoryBackfillProfileStore,
    ttl: int,
    clock: Clock,
) -> BackfillProfileStore:
    return CachedBackfillProfileStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BackfillProfileQuery:
    """Selects backfill profiles. Empty fields match all."""

    country: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: BackfillProfile) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BackfillProfile]) -> list[BackfillProfile]:
        matched: list[BackfillProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_backfill_profiles(store: BackfillProfileStore, query: BackfillProfileQuery) -> list[BackfillProfile]:
    return query.apply(store.list())


class BackfillProfileAdjuster(Protocol):
    """One step of the backfill profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BackfillProfile, value: float) -> float: ...


@dataclass
class MinimumBackfillProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BackfillProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredBackfillProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BackfillProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BackfillProfileRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: BackfillProfile, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class CapBackfillProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BackfillProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentBackfillProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BackfillProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BackfillProfileEngine:
    """Runs the backfill profile steps in order and keeps a trace of each."""

    steps: list[BackfillProfileAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BackfillProfile) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BackfillProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_backfill_profile_engine() -> BackfillProfileEngine:
    return BackfillProfileEngine(
        steps=[MinimumBackfillProfileAdjuster(minimum=44.3), TieredBackfillProfileAdjuster(bounds=[1552.0, 5480.0], rates=[0.82, 1.17]), BackfillProfileRateOffsetAdjuster(weight=1.72), CapBackfillProfileAdjuster(cap=26059.0), PercentBackfillProfileAdjuster(percent=-1.2)],
        trace=[],
        floor=4.3,
        ceiling=65586.6,
    )


@dataclass
class BackfillProfileView:
    """How screens and exports show a backfill profile."""

    code: str
    title: str
    country_text: str
    region: str
    rate: str
    segment: str
    row_count: str
    updated_at: str
    pinned: str
    reviewer: str
    status_label: str


def to_backfill_profile_view(item: BackfillProfile) -> BackfillProfileView:
    return BackfillProfileView(
        code=truncate(item.code, 40),
        title=item.title,
        country_text=item.country,
        region=item.region,
        rate=format(item.rate, ".2f"),
        segment=item.segment,
        row_count=str(item.row_count),
        updated_at=str(item.updated_at),
        pinned=f"{item.pinned}",
        reviewer=truncate(item.reviewer, 64),
        status_label=f"{item.status}".upper(),
    )


def to_backfill_profile_views(items: list[BackfillProfile]) -> list[BackfillProfileView]:
    views: list[BackfillProfileView] = []
    for item in items:
        views.append(to_backfill_profile_view(item))
    return views


def sum_backfill_profile_view(view: BackfillProfileView) -> float:
    parsed_rate = float(view.rate)
    parsed_row_count = int(view.row_count)
    parsed_updated_at = int(view.updated_at)
    return parsed_rate + float(parsed_row_count) + float(parsed_updated_at)


@dataclass
class BackfillProfileReport:
    """Totals of backfill profiles by country."""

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


def build_backfill_profile_report(title: str, items: list[BackfillProfile], clock: Clock) -> BackfillProfileReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return BackfillProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BackfillProfileManager:
    """Moves backfill profiles through their life cycle and keeps a journal of what it did."""

    store: BackfillProfileStore
    validator: BackfillProfileValidator
    clock: Clock
    journal: list[str]
    engine: BackfillProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(BackfillProfileStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BackfillProfileStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill profile {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_backfill_profile_manager(store: BackfillProfileStore, clock: Clock) -> BackfillProfileManager:
    return BackfillProfileManager(
        store=store,
        validator=default_backfill_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_backfill_profile_engine(),
    )


def backfill_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 62348.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 62348.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_backfill_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
