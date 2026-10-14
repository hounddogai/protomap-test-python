"""Manual join path profiles: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualJoinPathProfileStatus(StrEnum):
    """Where a manual join path profile is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualJoinPathProfile:
    """A manual join path profile. Its code is unique within a tenant."""

    code: str
    name: str
    freshness_hours: int
    created_at: int
    starts_at: int
    status: ManualJoinPathProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualJoinPathProfileStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualJoinPathProfileStatus) -> bool:
        match self.status:
            case ManualJoinPathProfileStatus.NEW:
                return next_ == ManualJoinPathProfileStatus.QUEUED
            case ManualJoinPathProfileStatus.QUEUED:
                match next_:
                    case ManualJoinPathProfileStatus.FAILED:
                        return True
                return False
            case ManualJoinPathProfileStatus.RUNNING:
                match next_:
                    case ManualJoinPathProfileStatus.FAILED:
                        return True
                return False
            case ManualJoinPathProfileStatus.DONE:
                return next_ == ManualJoinPathProfileStatus.FAILED
        return False

    def move_to(self, next_: ManualJoinPathProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual join path profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'manual join path profile'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.starts_at) - float(self.freshness_hours), 2)

    def copy(self) -> ManualJoinPathProfile:
        return ManualJoinPathProfile(
            code=self.code,
            name=self.name,
            freshness_hours=self.freshness_hours,
            created_at=self.created_at,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_join_path_profile(code: str, name: str) -> ManualJoinPathProfile:
    """Starts a manual join path profile in status new."""
    return ManualJoinPathProfile(
        code=code,
        name=name,
        freshness_hours=0,
        created_at=0,
        starts_at=0,
        status=ManualJoinPathProfileStatus.NEW,
    )


class ManualJoinPathProfileRule(Protocol):
    """A rule a manual join path profile must pass. Check returns its problems, or none."""

    def check(self, item: ManualJoinPathProfile) -> list[str]: ...


@dataclass
class ManualJoinPathProfileFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: ManualJoinPathProfile) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class ManualJoinPathProfileStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: ManualJoinPathProfile) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualJoinPathProfileNameLengthRule:
    max_length: int

    def check(self, item: ManualJoinPathProfile) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualJoinPathProfileValidator:
    """Runs every rule of a manual join path profile."""

    rules: list[ManualJoinPathProfileRule]

    def validate(self, item: ManualJoinPathProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualJoinPathProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualJoinPathProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_join_path_profile_validator() -> ManualJoinPathProfileValidator:
    return ManualJoinPathProfileValidator(
        rules=[ManualJoinPathProfileFreshnessHoursRangeRule(min=16, max=80), ManualJoinPathProfileStartsAtRangeRule(min=120, max=3600), ManualJoinPathProfileNameLengthRule(max_length=64)],
    )


class ManualJoinPathProfileStore(Protocol):
    """Keeps manual join path profiles by code."""

    def find(self, code: str) -> ManualJoinPathProfile | None: ...

    def save(self, item: ManualJoinPathProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualJoinPathProfile]: ...


@dataclass
class MemoryManualJoinPathProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualJoinPathProfile]
    order: list[str]

    def find(self, code: str) -> ManualJoinPathProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualJoinPathProfile) -> None:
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

    def list(self) -> list[ManualJoinPathProfile]:
        out: list[ManualJoinPathProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_join_path_profile_store() -> ManualJoinPathProfileStore:
    return MemoryManualJoinPathProfileStore(items={}, order=[])


@dataclass
class CachedManualJoinPathProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualJoinPathProfileStore
    entries: dict[str, ManualJoinPathProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualJoinPathProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualJoinPathProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualJoinPathProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualJoinPathProfile]:
        return self.inner.list()


def new_cached_manual_join_path_profile_store(
    inner: MemoryManualJoinPathProfileStore,
    ttl: int,
    clock: Clock,
) -> ManualJoinPathProfileStore:
    return CachedManualJoinPathProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualJoinPathProfileQuery:
    """Selects manual join path profiles. Empty fields match all."""

    name: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualJoinPathProfile) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualJoinPathProfile]) -> list[ManualJoinPathProfile]:
        matched: list[ManualJoinPathProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_join_path_profiles(
    store: ManualJoinPathProfileStore,
    query: ManualJoinPathProfileQuery,
) -> list[ManualJoinPathProfile]:
    return query.apply(store.list())


class ManualJoinPathProfileAdjuster(Protocol):
    """One step of the manual join path profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualJoinPathProfile, value: float) -> float: ...


@dataclass
class PercentManualJoinPathProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualJoinPathProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumManualJoinPathProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualJoinPathProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapManualJoinPathProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualJoinPathProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ManualJoinPathProfileEngine:
    """Runs the manual join path profile steps in order and keeps a trace of each."""

    steps: list[ManualJoinPathProfileAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualJoinPathProfile) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualJoinPathProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_join_path_profile_engine() -> ManualJoinPathProfileEngine:
    return ManualJoinPathProfileEngine(
        steps=[PercentManualJoinPathProfileAdjuster(percent=-8.0), MinimumManualJoinPathProfileAdjuster(minimum=10.8), CapManualJoinPathProfileAdjuster(cap=33031.0)],
        trace=[],
        floor=3.9,
        ceiling=67519.1,
    )


@dataclass
class ManualJoinPathProfileView:
    """How screens and exports show a manual join path profile."""

    code_text: str
    name: str
    freshness_hours: str
    created_at_text: str
    starts_at: str
    status_label: str


def to_manual_join_path_profile_view(item: ManualJoinPathProfile) -> ManualJoinPathProfileView:
    return ManualJoinPathProfileView(
        code_text=truncate(item.code, 120),
        name=item.name,
        freshness_hours=str(item.freshness_hours),
        created_at_text=str(item.created_at),
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_manual_join_path_profile_views(items: list[ManualJoinPathProfile]) -> list[ManualJoinPathProfileView]:
    views: list[ManualJoinPathProfileView] = []
    for item in items:
        views.append(to_manual_join_path_profile_view(item))
    return views


def sum_manual_join_path_profile_view(view: ManualJoinPathProfileView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_created_at = int(view.created_at_text)
    parsed_starts_at = int(view.starts_at)
    return float(parsed_freshness_hours) + float(parsed_created_at) + float(parsed_starts_at)


@dataclass
class ManualJoinPathProfileReport:
    """Totals of manual join path profiles by name."""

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


def build_manual_join_path_profile_report(
    title: str,
    items: list[ManualJoinPathProfile],
    clock: Clock,
) -> ManualJoinPathProfileReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return ManualJoinPathProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def manual_join_path_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.29
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def manual_join_path_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 82508.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 82508.0:
            break
        spent += amount
        accepted += 1
    return accepted


def manual_join_path_profile_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_manual_join_path_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
