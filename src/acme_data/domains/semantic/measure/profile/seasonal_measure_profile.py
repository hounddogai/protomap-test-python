"""Seasonal measure profiles: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.exception.dimension_schedule import (
    DimensionSchedule,
    normalize_dimension_schedule_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class SeasonalMeasureProfileStatus(StrEnum):
    """Where a seasonal measure profile is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SeasonalMeasureProfile:
    """A seasonal measure profile. Its code is unique within a tenant."""

    code: str
    name: str
    ceiling: float
    row_count: int
    budget: float
    created_at: int
    status: SeasonalMeasureProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalMeasureProfileStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SeasonalMeasureProfileStatus) -> bool:
        match self.status:
            case SeasonalMeasureProfileStatus.IDLE:
                match next_:
                    case SeasonalMeasureProfileStatus.READY | SeasonalMeasureProfileStatus.STOPPED:
                        return True
                return False
            case SeasonalMeasureProfileStatus.WARMING:
                return next_ == SeasonalMeasureProfileStatus.DRAINING
            case SeasonalMeasureProfileStatus.READY:
                match next_:
                    case SeasonalMeasureProfileStatus.DRAINING | SeasonalMeasureProfileStatus.STOPPED:
                        return True
                return False
            case SeasonalMeasureProfileStatus.DRAINING:
                return next_ == SeasonalMeasureProfileStatus.STOPPED
        return False

    def move_to(self, next_: SeasonalMeasureProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal measure profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'seasonal measure profile'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.created_at) * float(self.row_count), 2)

    def copy(self) -> SeasonalMeasureProfile:
        return SeasonalMeasureProfile(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            row_count=self.row_count,
            budget=self.budget,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_measure_profile(code: str, name: str) -> SeasonalMeasureProfile:
    """Starts a seasonal measure profile in status idle."""
    return SeasonalMeasureProfile(
        code=code,
        name=name,
        ceiling=0.0,
        row_count=0,
        budget=0.0,
        created_at=0,
        status=SeasonalMeasureProfileStatus.IDLE,
    )


class SeasonalMeasureProfileRule(Protocol):
    """A rule a seasonal measure profile must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalMeasureProfile) -> list[str]: ...


@dataclass
class SeasonalMeasureProfileRequiredCodeRule:
    message: str

    def check(self, item: SeasonalMeasureProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalMeasureProfileAllowedNameRule:
    allowed: list[str]

    def check(self, item: SeasonalMeasureProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is stale"]
        return []


@dataclass
class SeasonalMeasureProfileBudgetRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalMeasureProfile) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class SeasonalMeasureProfileValidator:
    """Runs every rule of a seasonal measure profile."""

    rules: list[SeasonalMeasureProfileRule]

    def validate(self, item: SeasonalMeasureProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalMeasureProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalMeasureProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_measure_profile_validator() -> SeasonalMeasureProfileValidator:
    return SeasonalMeasureProfileValidator(
        rules=[SeasonalMeasureProfileRequiredCodeRule(message="seasonal measure profile needs a value"), SeasonalMeasureProfileAllowedNameRule(allowed=["weighted"]), SeasonalMeasureProfileBudgetRangeRule(min=1.8, max=4149.9)],
    )


class SeasonalMeasureProfileStore(Protocol):
    """Keeps seasonal measure profiles by code."""

    def find(self, code: str) -> SeasonalMeasureProfile | None: ...

    def save(self, item: SeasonalMeasureProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalMeasureProfile]: ...


@dataclass
class MemorySeasonalMeasureProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalMeasureProfile]
    order: list[str]

    def find(self, code: str) -> SeasonalMeasureProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalMeasureProfile) -> None:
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

    def list(self) -> list[SeasonalMeasureProfile]:
        out: list[SeasonalMeasureProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_measure_profile_store() -> SeasonalMeasureProfileStore:
    return MemorySeasonalMeasureProfileStore(items={}, order=[])


@dataclass
class CachedSeasonalMeasureProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalMeasureProfileStore
    entries: dict[str, SeasonalMeasureProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalMeasureProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalMeasureProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalMeasureProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalMeasureProfile]:
        return self.inner.list()


def new_cached_seasonal_measure_profile_store(
    inner: MemorySeasonalMeasureProfileStore,
    ttl: int,
    clock: Clock,
) -> SeasonalMeasureProfileStore:
    return CachedSeasonalMeasureProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalMeasureProfileQuery:
    """Selects seasonal measure profiles. Empty fields match all."""

    name: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalMeasureProfile) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalMeasureProfile]) -> list[SeasonalMeasureProfile]:
        matched: list[SeasonalMeasureProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_measure_profiles(
    store: SeasonalMeasureProfileStore,
    query: SeasonalMeasureProfileQuery,
) -> list[SeasonalMeasureProfile]:
    return query.apply(store.list())


class SeasonalMeasureProfileModifier(Protocol):
    """One step of the seasonal measure profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalMeasureProfile, value: float) -> float: ...


@dataclass
class MinimumSeasonalMeasureProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalMeasureProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedSeasonalMeasureProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalMeasureProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalMeasureProfileCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: SeasonalMeasureProfile, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class NameSeasonalMeasureProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: SeasonalMeasureProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapSeasonalMeasureProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalMeasureProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SeasonalMeasureProfileEngine:
    """Runs the seasonal measure profile steps in order and keeps a trace of each."""

    steps: list[SeasonalMeasureProfileModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalMeasureProfile) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[SeasonalMeasureProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_measure_profile_engine(flags: Registry) -> SeasonalMeasureProfileEngine:
    return SeasonalMeasureProfileEngine(
        steps=[MinimumSeasonalMeasureProfileAdjuster(minimum=35.9), FlaggedSeasonalMeasureProfileAdjuster(flags=flags, flag="seasonal-measure-profile-strict", percent=-2.7), SeasonalMeasureProfileCreatedAtOffsetAdjuster(weight=1.38), NameSeasonalMeasureProfileAdjuster(factors={"south": 1.02, "west": 0.79, "central": 1.21}), CapSeasonalMeasureProfileAdjuster(cap=12542.0)],
        trace=[],
        floor=3.5,
        ceiling=76798.1,
    )


@dataclass
class SeasonalMeasureProfileView:
    """How screens and exports show a seasonal measure profile."""

    code: str
    name_text: str
    ceiling_text: str
    row_count_text: str
    budget: str
    created_at_text: str
    status_label: str


def to_seasonal_measure_profile_view(item: SeasonalMeasureProfile) -> SeasonalMeasureProfileView:
    return SeasonalMeasureProfileView(
        code=truncate(item.code, 120),
        name_text=item.name,
        ceiling_text=format(item.ceiling, ".2f"),
        row_count_text=str(item.row_count),
        budget=format(item.budget, ".2f"),
        created_at_text=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_measure_profile_views(items: list[SeasonalMeasureProfile]) -> list[SeasonalMeasureProfileView]:
    views: list[SeasonalMeasureProfileView] = []
    for item in items:
        views.append(to_seasonal_measure_profile_view(item))
    return views


def sum_seasonal_measure_profile_view(view: SeasonalMeasureProfileView) -> float:
    parsed_ceiling = float(view.ceiling_text)
    parsed_row_count = int(view.row_count_text)
    parsed_budget = float(view.budget)
    return parsed_ceiling + float(parsed_row_count) + parsed_budget


@dataclass
class SeasonalMeasureProfileDesk:
    """Moves seasonal measure profiles through their life cycle and keeps a journal of what it did."""

    store: SeasonalMeasureProfileStore
    validator: SeasonalMeasureProfileValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalMeasureProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal measure profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalMeasureProfileStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal measure profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalMeasureProfileStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal measure profile {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_seasonal_measure_profile_desk(
    store: SeasonalMeasureProfileStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalMeasureProfileDesk:
    return SeasonalMeasureProfileDesk(
        store=store,
        validator=default_seasonal_measure_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_measure_profile_engine(flags),
    )


def probe_seasonal_measure_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-measure-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def seasonal_measure_profile_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_dimension_schedules_for_profile(items: list[DimensionSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_seasonal_measure_profiles_from_schedule(items: list[DimensionSchedule]) -> list[SeasonalMeasureProfile]:
    out: list[SeasonalMeasureProfile] = []
    for item in items:
        derived = new_seasonal_measure_profile(item.code + "-draft", item.label())
        out.append(derived)
    return out


def score_seasonal_measure_profile(item: SeasonalMeasureProfile) -> str:
    return normalize_dimension_schedule_code(item.code)
