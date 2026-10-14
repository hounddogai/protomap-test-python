"""Glossary term variances: the record, its validation rules, stores, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.steward.entry.steward_entry import StewardEntry
from acme_data.domains.catalogops.steward.entry.steward_variance import steward_variance_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class GlossaryTermVarianceStatus(StrEnum):
    """Where a glossary term variance is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlossaryTermVariance:
    """A glossary term variance. Its code is unique within a tenant."""

    code: str
    name: str
    active: bool
    partition: str
    starts_at: int
    batch_size: int
    freshness_hours: int
    title: str
    status: GlossaryTermVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermVarianceStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermVarianceStatus) -> bool:
        match self.status:
            case GlossaryTermVarianceStatus.REQUESTED:
                return next_ == GlossaryTermVarianceStatus.GRANTED
            case GlossaryTermVarianceStatus.GRANTED:
                match next_:
                    case GlossaryTermVarianceStatus.REVOKED | GlossaryTermVarianceStatus.EXPIRED:
                        return True
                return False
            case GlossaryTermVarianceStatus.REVOKED:
                return next_ == GlossaryTermVarianceStatus.EXPIRED
        return False

    def move_to(self, next_: GlossaryTermVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_total(self) -> float:
        return round(float(self.freshness_hours) + float(self.batch_size), 2)

    def copy(self) -> GlossaryTermVariance:
        return GlossaryTermVariance(
            code=self.code,
            name=self.name,
            active=self.active,
            partition=self.partition,
            starts_at=self.starts_at,
            batch_size=self.batch_size,
            freshness_hours=self.freshness_hours,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_glossary_term_variance(code: str, name: str) -> GlossaryTermVariance:
    """Starts a glossary term variance in status requested."""
    return GlossaryTermVariance(
        code=code,
        name=name,
        active=False,
        partition="",
        starts_at=0,
        batch_size=0,
        freshness_hours=0,
        title="",
        status=GlossaryTermVarianceStatus.REQUESTED,
    )


class GlossaryTermVarianceRule(Protocol):
    """A rule a glossary term variance must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermVariance) -> list[str]: ...


@dataclass
class GlossaryTermVarianceNameLengthRule:
    max_length: int

    def check(self, item: GlossaryTermVariance) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermVarianceFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: GlossaryTermVariance) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlossaryTermVarianceActiveGuardRule:
    limit: int

    def check(self, item: GlossaryTermVariance) -> list[str]:
        if item.active and item.starts_at > self.limit:
            return [f"starts at {item.starts_at} exceeds {self.limit} while active"]
        return []


@dataclass
class GlossaryTermVarianceRequiredPartitionRule:
    message: str

    def check(self, item: GlossaryTermVariance) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermVarianceRequiredTitleRule:
    message: str

    def check(self, item: GlossaryTermVariance) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermVarianceRequiredCodeRule:
    message: str

    def check(self, item: GlossaryTermVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermVarianceValidator:
    """Runs every rule of a glossary term variance."""

    rules: list[GlossaryTermVarianceRule]

    def validate(self, item: GlossaryTermVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlossaryTermVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_variance_validator() -> GlossaryTermVarianceValidator:
    return GlossaryTermVarianceValidator(
        rules=[GlossaryTermVarianceNameLengthRule(max_length=255), GlossaryTermVarianceFreshnessHoursRangeRule(min=32, max=255), GlossaryTermVarianceActiveGuardRule(limit=255), GlossaryTermVarianceRequiredPartitionRule(message="glossary term variance needs this field"), GlossaryTermVarianceRequiredTitleRule(message="glossary term variance needs an entry"), GlossaryTermVarianceRequiredCodeRule(message="glossary term variance needs a value")],
    )


class GlossaryTermVarianceStore(Protocol):
    """Keeps glossary term variances by code."""

    def find(self, code: str) -> GlossaryTermVariance | None: ...

    def save(self, item: GlossaryTermVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlossaryTermVariance]: ...


@dataclass
class MemoryGlossaryTermVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlossaryTermVariance]
    order: list[str]

    def find(self, code: str) -> GlossaryTermVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlossaryTermVariance) -> None:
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

    def list(self) -> list[GlossaryTermVariance]:
        out: list[GlossaryTermVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_glossary_term_variance_store() -> GlossaryTermVarianceStore:
    return MemoryGlossaryTermVarianceStore(items={}, order=[])


@dataclass
class CachedGlossaryTermVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlossaryTermVarianceStore
    entries: dict[str, GlossaryTermVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlossaryTermVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlossaryTermVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlossaryTermVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlossaryTermVariance]:
        return self.inner.list()


def new_cached_glossary_term_variance_store(
    inner: MemoryGlossaryTermVarianceStore,
    ttl: int,
    clock: Clock,
) -> GlossaryTermVarianceStore:
    return CachedGlossaryTermVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlossaryTermVarianceQuery:
    """Selects glossary term variances. Empty fields match all."""

    name: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlossaryTermVariance) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlossaryTermVariance]) -> list[GlossaryTermVariance]:
        matched: list[GlossaryTermVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_glossary_term_variances(
    store: GlossaryTermVarianceStore,
    query: GlossaryTermVarianceQuery,
) -> list[GlossaryTermVariance]:
    return query.apply(store.list())


class GlossaryTermVarianceModifier(Protocol):
    """One step of the glossary term variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlossaryTermVariance, value: float) -> float: ...


@dataclass
class TieredGlossaryTermVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlossaryTermVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapGlossaryTermVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlossaryTermVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentGlossaryTermVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlossaryTermVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedGlossaryTermVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlossaryTermVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumGlossaryTermVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlossaryTermVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NameGlossaryTermVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: GlossaryTermVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlossaryTermVarianceEngine:
    """Runs the glossary term variance steps in order and keeps a trace of each."""

    steps: list[GlossaryTermVarianceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlossaryTermVariance) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[GlossaryTermVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_glossary_term_variance_engine(flags: Registry) -> GlossaryTermVarianceEngine:
    return GlossaryTermVarianceEngine(
        steps=[TieredGlossaryTermVarianceAdjuster(bounds=[1245.0, 4136.0, 8452.0, 9386.0], rates=[0.96, 0.96, 1.17, 0.91]), CapGlossaryTermVarianceAdjuster(cap=42109.0), PercentGlossaryTermVarianceAdjuster(percent=20.9), FlaggedGlossaryTermVarianceAdjuster(flags=flags, flag="glossary-term-variance-batched", percent=2.2), MinimumGlossaryTermVarianceAdjuster(minimum=35.0), NameGlossaryTermVarianceAdjuster(factors={"central": 0.95, "west": 0.71, "south": 0.99})],
        trace=[],
        floor=2.7,
        ceiling=43876.1,
    )


def probe_glossary_term_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("glossary-term-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def glossary_term_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.65
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_steward_entries_for_variance(items: list[StewardEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_glossary_term_variances_from_entry(items: list[StewardEntry]) -> list[GlossaryTermVariance]:
    out: list[GlossaryTermVariance] = []
    for item in items:
        derived = new_glossary_term_variance(item.code + "-next", item.label())
        out.append(derived)
    return out


def project_glossary_term_variance(item: GlossaryTermVariance) -> str:
    return steward_variance_bucket(item.weighted_total())
