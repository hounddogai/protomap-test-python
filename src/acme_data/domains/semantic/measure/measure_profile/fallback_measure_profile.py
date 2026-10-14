"""Fallback measure profiles: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackMeasureProfileStatus(StrEnum):
    """Where a fallback measure profile is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FallbackMeasureProfile:
    """A fallback measure profile. Its code is unique within a tenant."""

    code: str
    name: str
    expires_at: int
    drift: float
    region: str
    budget: float
    status: FallbackMeasureProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackMeasureProfileStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FallbackMeasureProfileStatus) -> bool:
        match self.status:
            case FallbackMeasureProfileStatus.OPEN:
                match next_:
                    case FallbackMeasureProfileStatus.ARCHIVED:
                        return True
                return False
            case FallbackMeasureProfileStatus.IN_REVIEW:
                match next_:
                    case FallbackMeasureProfileStatus.REOPENED:
                        return True
                return False
            case FallbackMeasureProfileStatus.RESOLVED:
                return next_ == FallbackMeasureProfileStatus.REOPENED
            case FallbackMeasureProfileStatus.REOPENED:
                match next_:
                    case FallbackMeasureProfileStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackMeasureProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback measure profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'fallback measure profile'} {self.code}"

    def weighted_total(self) -> float:
        return round(self.drift - float(self.expires_at), 2)

    def copy(self) -> FallbackMeasureProfile:
        return FallbackMeasureProfile(
            code=self.code,
            name=self.name,
            expires_at=self.expires_at,
            drift=self.drift,
            region=self.region,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_fallback_measure_profile(code: str, name: str) -> FallbackMeasureProfile:
    """Starts a fallback measure profile in status open."""
    return FallbackMeasureProfile(
        code=code,
        name=name,
        expires_at=0,
        drift=0.0,
        region="",
        budget=0.0,
        status=FallbackMeasureProfileStatus.OPEN,
    )


class FallbackMeasureProfileRule(Protocol):
    """A rule a fallback measure profile must pass. Check returns its problems, or none."""

    def check(self, item: FallbackMeasureProfile) -> list[str]: ...


@dataclass
class FallbackMeasureProfileNameLengthRule:
    max_length: int

    def check(self, item: FallbackMeasureProfile) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackMeasureProfileAllowedNameRule:
    allowed: list[str]

    def check(self, item: FallbackMeasureProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is missing"]
        return []


@dataclass
class FallbackMeasureProfileRequiredCodeRule:
    message: str

    def check(self, item: FallbackMeasureProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackMeasureProfileExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: FallbackMeasureProfile) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackMeasureProfileRegionLengthRule:
    max_length: int

    def check(self, item: FallbackMeasureProfile) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackMeasureProfileDriftRangeRule:
    min: float
    max: float

    def check(self, item: FallbackMeasureProfile) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class FallbackMeasureProfileValidator:
    """Runs every rule of a fallback measure profile."""

    rules: list[FallbackMeasureProfileRule]

    def validate(self, item: FallbackMeasureProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackMeasureProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackMeasureProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_measure_profile_validator() -> FallbackMeasureProfileValidator:
    return FallbackMeasureProfileValidator(
        rules=[FallbackMeasureProfileNameLengthRule(max_length=1000), FallbackMeasureProfileAllowedNameRule(allowed=["scheduled"]), FallbackMeasureProfileRequiredCodeRule(message="fallback measure profile needs an entry"), FallbackMeasureProfileExpiresAtRangeRule(min=120, max=86400), FallbackMeasureProfileRegionLengthRule(max_length=120), FallbackMeasureProfileDriftRangeRule(min=5.4, max=4933.6)],
    )


class FallbackMeasureProfileStore(Protocol):
    """Keeps fallback measure profiles by code."""

    def find(self, code: str) -> FallbackMeasureProfile | None: ...

    def save(self, item: FallbackMeasureProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackMeasureProfile]: ...


@dataclass
class MemoryFallbackMeasureProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackMeasureProfile]
    order: list[str]

    def find(self, code: str) -> FallbackMeasureProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackMeasureProfile) -> None:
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

    def list(self) -> list[FallbackMeasureProfile]:
        out: list[FallbackMeasureProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_measure_profile_store() -> FallbackMeasureProfileStore:
    return MemoryFallbackMeasureProfileStore(items={}, order=[])


@dataclass
class CachedFallbackMeasureProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackMeasureProfileStore
    entries: dict[str, FallbackMeasureProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackMeasureProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackMeasureProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackMeasureProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackMeasureProfile]:
        return self.inner.list()


def new_cached_fallback_measure_profile_store(
    inner: MemoryFallbackMeasureProfileStore,
    ttl: int,
    clock: Clock,
) -> FallbackMeasureProfileStore:
    return CachedFallbackMeasureProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackMeasureProfileQuery:
    """Selects fallback measure profiles. Empty fields match all."""

    region: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackMeasureProfile) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackMeasureProfile]) -> list[FallbackMeasureProfile]:
        matched: list[FallbackMeasureProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_measure_profiles(
    store: FallbackMeasureProfileStore,
    query: FallbackMeasureProfileQuery,
) -> list[FallbackMeasureProfile]:
    return query.apply(store.list())


@dataclass
class FallbackMeasureProfileReport:
    """Totals of fallback measure profiles by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_fallback_measure_profile_report(
    title: str,
    items: list[FallbackMeasureProfile],
    clock: Clock,
) -> FallbackMeasureProfileReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return FallbackMeasureProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_fallback_measure_profile_code(code: str) -> str:
    """Puts a fallback measure profile code in its canonical FMP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FMP-"):
        return clean
    return f"FMP-{clean.replace(' ', '-')}"


def classify_fallback_measure_profile(score: float) -> str:
    """Names the band a fallback measure profile score falls in."""
    if score < 2.3:
        return "medium"
    if score < 31.2:
        return "minimal"
    if score < 71.8:
        return "watch"
    if score < 97.5:
        return "ok"
    return "critical"


def probe_fallback_measure_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-measure-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
