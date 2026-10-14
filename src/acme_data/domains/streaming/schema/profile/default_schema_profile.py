"""Default schema profiles: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultSchemaProfileStatus(StrEnum):
    """Where a default schema profile is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DefaultSchemaProfile:
    """A default schema profile. Its code is unique within a tenant."""

    code: str
    title: str
    pinned: bool
    budget: float
    source: str
    limit: int
    external_ref: str
    version: int
    notes: str
    status: DefaultSchemaProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultSchemaProfileStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DefaultSchemaProfileStatus) -> bool:
        match self.status:
            case DefaultSchemaProfileStatus.IDLE:
                return next_ == DefaultSchemaProfileStatus.READY or next_ == DefaultSchemaProfileStatus.STOPPED
            case DefaultSchemaProfileStatus.WARMING:
                match next_:
                    case DefaultSchemaProfileStatus.DRAINING | DefaultSchemaProfileStatus.STOPPED:
                        return True
                return False
            case DefaultSchemaProfileStatus.READY:
                return next_ == DefaultSchemaProfileStatus.DRAINING
            case DefaultSchemaProfileStatus.DRAINING:
                match next_:
                    case DefaultSchemaProfileStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultSchemaProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default schema profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_exposure(self) -> float:
        return round(float(self.version) + float(self.limit), 2)

    def copy(self) -> DefaultSchemaProfile:
        return DefaultSchemaProfile(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            budget=self.budget,
            source=self.source,
            limit=self.limit,
            external_ref=self.external_ref,
            version=self.version,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_default_schema_profile(code: str, title: str) -> DefaultSchemaProfile:
    """Starts a default schema profile in status idle."""
    return DefaultSchemaProfile(
        code=code,
        title=title,
        pinned=False,
        budget=0.0,
        source="",
        limit=0,
        external_ref="",
        version=0,
        notes="",
        status=DefaultSchemaProfileStatus.IDLE,
    )


class DefaultSchemaProfileRule(Protocol):
    """A rule a default schema profile must pass. Check returns its problems, or none."""

    def check(self, item: DefaultSchemaProfile) -> list[str]: ...


@dataclass
class DefaultSchemaProfileVersionRangeRule:
    min: int
    max: int

    def check(self, item: DefaultSchemaProfile) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultSchemaProfileRequiredExternalRefRule:
    message: str

    def check(self, item: DefaultSchemaProfile) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultSchemaProfileBudgetRangeRule:
    min: float
    max: float

    def check(self, item: DefaultSchemaProfile) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class DefaultSchemaProfileValidator:
    """Runs every rule of a default schema profile."""

    rules: list[DefaultSchemaProfileRule]

    def validate(self, item: DefaultSchemaProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultSchemaProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultSchemaProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_schema_profile_validator() -> DefaultSchemaProfileValidator:
    return DefaultSchemaProfileValidator(
        rules=[DefaultSchemaProfileVersionRangeRule(min=80, max=86400), DefaultSchemaProfileRequiredExternalRefRule(message="default schema profile needs this field"), DefaultSchemaProfileBudgetRangeRule(min=1.9, max=2414.3)],
    )


class DefaultSchemaProfileStore(Protocol):
    """Keeps default schema profiles by code."""

    def find(self, code: str) -> DefaultSchemaProfile | None: ...

    def save(self, item: DefaultSchemaProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultSchemaProfile]: ...


@dataclass
class MemoryDefaultSchemaProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultSchemaProfile]
    order: list[str]

    def find(self, code: str) -> DefaultSchemaProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultSchemaProfile) -> None:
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

    def list(self) -> list[DefaultSchemaProfile]:
        out: list[DefaultSchemaProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_schema_profile_store() -> DefaultSchemaProfileStore:
    return MemoryDefaultSchemaProfileStore(items={}, order=[])


@dataclass
class CachedDefaultSchemaProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultSchemaProfileStore
    entries: dict[str, DefaultSchemaProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultSchemaProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultSchemaProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultSchemaProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultSchemaProfile]:
        return self.inner.list()


def new_cached_default_schema_profile_store(
    inner: MemoryDefaultSchemaProfileStore,
    ttl: int,
    clock: Clock,
) -> DefaultSchemaProfileStore:
    return CachedDefaultSchemaProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultSchemaProfileQuery:
    """Selects default schema profiles. Empty fields match all."""

    source: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultSchemaProfile) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultSchemaProfile]) -> list[DefaultSchemaProfile]:
        matched: list[DefaultSchemaProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_schema_profiles(
    store: DefaultSchemaProfileStore,
    query: DefaultSchemaProfileQuery,
) -> list[DefaultSchemaProfile]:
    return query.apply(store.list())


class DefaultSchemaProfileModifier(Protocol):
    """One step of the default schema profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultSchemaProfile, value: float) -> float: ...


@dataclass
class DefaultSchemaProfileVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: DefaultSchemaProfile, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class RoundingDefaultSchemaProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultSchemaProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentDefaultSchemaProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultSchemaProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumDefaultSchemaProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultSchemaProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SourceDefaultSchemaProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: DefaultSchemaProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedDefaultSchemaProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultSchemaProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultSchemaProfileEngine:
    """Runs the default schema profile steps in order and keeps a trace of each."""

    steps: list[DefaultSchemaProfileModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultSchemaProfile) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultSchemaProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_schema_profile_engine(flags: Registry) -> DefaultSchemaProfileEngine:
    return DefaultSchemaProfileEngine(
        steps=[DefaultSchemaProfileVersionOffsetAdjuster(weight=0.65), RoundingDefaultSchemaProfileAdjuster(step=0.25), PercentDefaultSchemaProfileAdjuster(percent=14.5), MinimumDefaultSchemaProfileAdjuster(minimum=32.4), SourceDefaultSchemaProfileAdjuster(factors={"west": 1.29, "online": 1.31}), FlaggedDefaultSchemaProfileAdjuster(flags=flags, flag="default-schema-profile-adaptive", percent=-4.8)],
        trace=[],
        floor=0.0,
        ceiling=9584.7,
    )


@dataclass
class DefaultSchemaProfileReport:
    """Totals of default schema profiles by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_default_schema_profile_report(
    title: str,
    items: list[DefaultSchemaProfile],
    clock: Clock,
) -> DefaultSchemaProfileReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return DefaultSchemaProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultSchemaProfileManager:
    """Moves default schema profiles through their life cycle and keeps a journal of what it did."""

    store: DefaultSchemaProfileStore
    validator: DefaultSchemaProfileValidator
    clock: Clock
    journal: list[str]
    engine: DefaultSchemaProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default schema profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultSchemaProfileStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default schema profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultSchemaProfileStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default schema profile {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_default_schema_profile_manager(
    store: DefaultSchemaProfileStore,
    clock: Clock,
    flags: Registry,
) -> DefaultSchemaProfileManager:
    return DefaultSchemaProfileManager(
        store=store,
        validator=default_default_schema_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_default_schema_profile_engine(flags),
    )


def default_schema_profile_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def default_schema_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.6
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_default_schema_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-schema-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
