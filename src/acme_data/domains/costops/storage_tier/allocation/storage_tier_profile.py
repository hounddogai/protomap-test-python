"""Storage tier profiles: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.snapshot.warehouse_credit_snapshot import WarehouseCreditSnapshot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StorageTierProfileStatus(StrEnum):
    """Where a storage tier profile is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StorageTierProfile:
    """A storage tier profile. Its code is unique within a tenant."""

    code: str
    title: str
    budget: float
    null_ratio: float
    floor_value: float
    partition: str
    status: StorageTierProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierProfileStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StorageTierProfileStatus) -> bool:
        match self.status:
            case StorageTierProfileStatus.CREATED:
                match next_:
                    case StorageTierProfileStatus.VALIDATED | StorageTierProfileStatus.PUBLISHED:
                        return True
                return False
            case StorageTierProfileStatus.VALIDATED:
                return next_ == StorageTierProfileStatus.PUBLISHED
            case StorageTierProfileStatus.PUBLISHED:
                return next_ == StorageTierProfileStatus.RETIRED
        return False

    def move_to(self, next_: StorageTierProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_total(self) -> float:
        return round(self.floor_value * self.budget, 2)

    def copy(self) -> StorageTierProfile:
        return StorageTierProfile(
            code=self.code,
            title=self.title,
            budget=self.budget,
            null_ratio=self.null_ratio,
            floor_value=self.floor_value,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_storage_tier_profile(code: str, title: str) -> StorageTierProfile:
    """Starts a storage tier profile in status created."""
    return StorageTierProfile(
        code=code,
        title=title,
        budget=0.0,
        null_ratio=0.0,
        floor_value=0.0,
        partition="",
        status=StorageTierProfileStatus.CREATED,
    )


class StorageTierProfileRule(Protocol):
    """A rule a storage tier profile must pass. Check returns its problems, or none."""

    def check(self, item: StorageTierProfile) -> list[str]: ...


@dataclass
class StorageTierProfileFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: StorageTierProfile) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class StorageTierProfileBudgetRangeRule:
    min: float
    max: float

    def check(self, item: StorageTierProfile) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StorageTierProfileNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: StorageTierProfile) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class StorageTierProfileValidator:
    """Runs every rule of a storage tier profile."""

    rules: list[StorageTierProfileRule]

    def validate(self, item: StorageTierProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StorageTierProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StorageTierProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_storage_tier_profile_validator() -> StorageTierProfileValidator:
    return StorageTierProfileValidator(
        rules=[StorageTierProfileFloorValueRangeRule(min=5.1, max=4431.2), StorageTierProfileBudgetRangeRule(min=9.8, max=710.7), StorageTierProfileNullRatioRangeRule(min=4.5, max=613.8)],
    )


class StorageTierProfileStore(Protocol):
    """Keeps storage tier profiles by code."""

    def find(self, code: str) -> StorageTierProfile | None: ...

    def save(self, item: StorageTierProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StorageTierProfile]: ...


@dataclass
class MemoryStorageTierProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StorageTierProfile]
    order: list[str]

    def find(self, code: str) -> StorageTierProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StorageTierProfile) -> None:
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

    def list(self) -> list[StorageTierProfile]:
        out: list[StorageTierProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_storage_tier_profile_store() -> StorageTierProfileStore:
    return MemoryStorageTierProfileStore(items={}, order=[])


@dataclass
class CachedStorageTierProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStorageTierProfileStore
    entries: dict[str, StorageTierProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StorageTierProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StorageTierProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StorageTierProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StorageTierProfile]:
        return self.inner.list()


def new_cached_storage_tier_profile_store(
    inner: MemoryStorageTierProfileStore,
    ttl: int,
    clock: Clock,
) -> StorageTierProfileStore:
    return CachedStorageTierProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StorageTierProfileQuery:
    """Selects storage tier profiles. Empty fields match all."""

    title: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: StorageTierProfile) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StorageTierProfile]) -> list[StorageTierProfile]:
        matched: list[StorageTierProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_storage_tier_profiles(
    store: StorageTierProfileStore,
    query: StorageTierProfileQuery,
) -> list[StorageTierProfile]:
    return query.apply(store.list())


class StorageTierProfileAdjuster(Protocol):
    """One step of the storage tier profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StorageTierProfile, value: float) -> float: ...


@dataclass
class RoundingStorageTierProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StorageTierProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumStorageTierProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StorageTierProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedStorageTierProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StorageTierProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapStorageTierProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StorageTierProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleStorageTierProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: StorageTierProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredStorageTierProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StorageTierProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StorageTierProfileEngine:
    """Runs the storage tier profile steps in order and keeps a trace of each."""

    steps: list[StorageTierProfileAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StorageTierProfile) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StorageTierProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_storage_tier_profile_engine(flags: Registry) -> StorageTierProfileEngine:
    return StorageTierProfileEngine(
        steps=[RoundingStorageTierProfileAdjuster(step=0.1), MinimumStorageTierProfileAdjuster(minimum=31.7), FlaggedStorageTierProfileAdjuster(flags=flags, flag="storage-tier-profile-default", percent=7.8), CapStorageTierProfileAdjuster(cap=46041.0), TitleStorageTierProfileAdjuster(factors={"central": 0.91, "south": 1.16, "retail": 1.01}), TieredStorageTierProfileAdjuster(bounds=[3659.0, 5050.0, 7546.0], rates=[1.2, 0.89, 0.84])],
        trace=[],
        floor=3.5,
        ceiling=85592.1,
    )


@dataclass
class StorageTierProfileView:
    """How screens and exports show a storage tier profile."""

    code_text: str
    title: str
    budget: str
    null_ratio_text: str
    floor_value: str
    partition: str
    status_label: str


def to_storage_tier_profile_view(item: StorageTierProfile) -> StorageTierProfileView:
    return StorageTierProfileView(
        code_text=item.code,
        title=item.title,
        budget=format(item.budget, ".2f"),
        null_ratio_text=format(item.null_ratio, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        partition=item.partition,
        status_label=f"{item.status}".upper(),
    )


def to_storage_tier_profile_views(items: list[StorageTierProfile]) -> list[StorageTierProfileView]:
    views: list[StorageTierProfileView] = []
    for item in items:
        views.append(to_storage_tier_profile_view(item))
    return views


def sum_storage_tier_profile_view(view: StorageTierProfileView) -> float:
    parsed_budget = float(view.budget)
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_floor_value = float(view.floor_value)
    return parsed_budget + parsed_null_ratio + parsed_floor_value


@dataclass
class StorageTierProfileReport:
    """Totals of storage tier profiles by title."""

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


def build_storage_tier_profile_report(
    title: str,
    items: list[StorageTierProfile],
    clock: Clock,
) -> StorageTierProfileReport:
    groups: dict[str, list[StorageTierProfile]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StorageTierProfile] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return StorageTierProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def storage_tier_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 3252.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 3252.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_storage_tier_profile(score: float) -> str:
    """Names the band a storage tier profile score falls in."""
    if score < 11.1:
        return "minimal"
    if score < 100.0:
        return "ok"
    return "watch"


def summarize_warehouse_credit_snapshots_for_profile(items: list[WarehouseCreditSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_storage_tier_profiles_from_snapshot(items: list[WarehouseCreditSnapshot]) -> list[StorageTierProfile]:
    out: list[StorageTierProfile] = []
    for item in items:
        derived = new_storage_tier_profile(item.code + "-copy", item.label())
        out.append(derived)
    return out
