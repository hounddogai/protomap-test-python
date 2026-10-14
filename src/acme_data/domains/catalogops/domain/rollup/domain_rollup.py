"""Domain rollups: the record, its validation rules, stores, calculation, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.default_domain_checkpoint.domain_claim import classify_domain_claim
from acme_data.domains.catalogops.domain.default_domain_checkpoint.legacy_domain_target import LegacyDomainTarget
from acme_data.domains.catalogops.tag_policy.policy_entry.batched_tag_policy_entry import BatchedTagPolicyEntry
from acme_data.domains.catalogops.tag_policy.policy_entry.default_tag_policy_snapshot import (
    default_tag_policy_snapshot_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class DomainRollupStatus(StrEnum):
    """Where a domain rollup is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DomainRollup:
    """A domain rollup as the domain team keeps it."""

    code: str
    name: str
    owner_id: str
    region: str
    drift: float
    duration_minutes: int
    attributes: dict[str, str]
    dataset_id: str
    score: float
    attempts: int
    status: DomainRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainRollupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DomainRollupStatus) -> bool:
        match self.status:
            case DomainRollupStatus.PLANNED:
                match next_:
                    case DomainRollupStatus.COMPLETED:
                        return True
                return False
            case DomainRollupStatus.SCHEDULED:
                match next_:
                    case DomainRollupStatus.IN_PROGRESS | DomainRollupStatus.COMPLETED:
                        return True
                return False
            case DomainRollupStatus.IN_PROGRESS:
                match next_:
                    case DomainRollupStatus.CANCELLED:
                        return True
                return False
            case DomainRollupStatus.COMPLETED:
                match next_:
                    case DomainRollupStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DomainRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'domain rollup'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_load(self) -> float:
        return round(float(self.attempts) * self.score, 2)

    def copy(self) -> DomainRollup:
        return DomainRollup(
            code=self.code,
            name=self.name,
            owner_id=self.owner_id,
            region=self.region,
            drift=self.drift,
            duration_minutes=self.duration_minutes,
            attributes=self.attributes,
            dataset_id=self.dataset_id,
            score=self.score,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_domain_rollup(code: str, name: str) -> DomainRollup:
    """Starts a domain rollup in status planned."""
    return DomainRollup(
        code=code,
        name=name,
        owner_id="",
        region="",
        drift=0.0,
        duration_minutes=0,
        attributes={},
        dataset_id="",
        score=0.0,
        attempts=0,
        status=DomainRollupStatus.PLANNED,
    )


class DomainRollupRule(Protocol):
    """A rule a domain rollup must pass. Check returns its problems, or none."""

    def check(self, item: DomainRollup) -> list[str]: ...


@dataclass
class DomainRollupNameLengthRule:
    max_length: int

    def check(self, item: DomainRollup) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainRollupRegionLengthRule:
    max_length: int

    def check(self, item: DomainRollup) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainRollupAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: DomainRollup) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DomainRollupRequiredOwnerIdRule:
    message: str

    def check(self, item: DomainRollup) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainRollupRequiredRegionRule:
    message: str

    def check(self, item: DomainRollup) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainRollupValidator:
    """Runs every rule of a domain rollup."""

    rules: list[DomainRollupRule]

    def validate(self, item: DomainRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DomainRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_rollup_validator() -> DomainRollupValidator:
    return DomainRollupValidator(
        rules=[DomainRollupNameLengthRule(max_length=80), DomainRollupRegionLengthRule(max_length=16), DomainRollupAttemptsRangeRule(min=80, max=86400), DomainRollupRequiredOwnerIdRule(message="domain rollup needs a value"), DomainRollupRequiredRegionRule(message="domain rollup needs this field")],
    )


class DomainRollupStore(Protocol):
    """Keeps domain rollups by code."""

    def find(self, code: str) -> DomainRollup | None: ...

    def save(self, item: DomainRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DomainRollup]: ...


@dataclass
class MemoryDomainRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DomainRollup]
    order: list[str]

    def find(self, code: str) -> DomainRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DomainRollup) -> None:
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

    def list(self) -> list[DomainRollup]:
        out: list[DomainRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_domain_rollup_store() -> DomainRollupStore:
    return MemoryDomainRollupStore(items={}, order=[])


@dataclass
class CachedDomainRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDomainRollupStore
    entries: dict[str, DomainRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DomainRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DomainRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DomainRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DomainRollup]:
        return self.inner.list()


def new_cached_domain_rollup_store(inner: MemoryDomainRollupStore, ttl: int, clock: Clock) -> DomainRollupStore:
    return CachedDomainRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DomainRollupQuery:
    """Selects domain rollups. Empty fields match all."""

    region: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: DomainRollup) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DomainRollup]) -> list[DomainRollup]:
        matched: list[DomainRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_domain_rollups(store: DomainRollupStore, query: DomainRollupQuery) -> list[DomainRollup]:
    return query.apply(store.list())


class DomainRollupStep(Protocol):
    """One step of the domain rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DomainRollup, value: float) -> float: ...


@dataclass
class MinimumDomainRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DomainRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentDomainRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DomainRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedDomainRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DomainRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDomainRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DomainRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DomainRollupScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: DomainRollup, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class DomainRollupEngine:
    """Runs the domain rollup steps in order and keeps a trace of each."""

    steps: list[DomainRollupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DomainRollup) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[DomainRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_domain_rollup_engine(flags: Registry) -> DomainRollupEngine:
    return DomainRollupEngine(
        steps=[MinimumDomainRollupAdjuster(minimum=13.0), PercentDomainRollupAdjuster(percent=3.0), FlaggedDomainRollupAdjuster(flags=flags, flag="domain-rollup-regional", percent=-5.5), TieredDomainRollupAdjuster(bounds=[298.0, 995.0], rates=[1.19, 1.06]), DomainRollupScoreOffsetAdjuster(weight=1.3)],
        trace=[],
        floor=2.4,
        ceiling=79209.9,
    )


@dataclass
class DomainRollupCoordinator:
    """Moves domain rollups through their life cycle and keeps a journal of what it did."""

    store: DomainRollupStore
    validator: DomainRollupValidator
    clock: Clock
    journal: list[str]
    engine: DomainRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(DomainRollupStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DomainRollupStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain rollup {code} not found")
        result = self.engine.evaluate(item)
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


def new_domain_rollup_coordinator(
    store: DomainRollupStore,
    clock: Clock,
    flags: Registry,
) -> DomainRollupCoordinator:
    return DomainRollupCoordinator(
        store=store,
        validator=default_domain_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_domain_rollup_engine(flags),
    )


def classify_domain_rollup(score: float) -> str:
    """Names the band a domain rollup score falls in."""
    if score < 43.7:
        return "ok"
    if score < 81.9:
        return "low"
    return "minimal"


def domain_rollup_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_legacy_domain_targets_for_rollup(items: list[LegacyDomainTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_domain_rollups_from_target(items: list[LegacyDomainTarget]) -> list[DomainRollup]:
    out: list[DomainRollup] = []
    for item in items:
        derived = new_domain_rollup(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def summarize_domain_rollup(item: DomainRollup) -> str:
    return classify_domain_claim(item.adjusted_load())


def summarize_batched_tag_policy_entries_for_rollup(items: list[BatchedTagPolicyEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_domain_rollups_from_entry(items: list[BatchedTagPolicyEntry]) -> list[DomainRollup]:
    out: list[DomainRollup] = []
    for item in items:
        derived = new_domain_rollup(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def summarize_domain_rollup_extra(item: DomainRollup) -> float:
    return default_tag_policy_snapshot_weight(1, True)
