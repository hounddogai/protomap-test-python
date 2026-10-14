"""Legacy domain tiers: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class LegacyDomainTierStatus(StrEnum):
    """Where a legacy domain tier is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LegacyDomainTier:
    """One legacy domain tier, with what the planners need to act on it."""

    code: str
    title: str
    ceiling: float
    checksum: str
    column: str
    accuracy: float
    freshness_hours: int
    sequence: int
    status: LegacyDomainTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyDomainTierStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LegacyDomainTierStatus) -> bool:
        match self.status:
            case LegacyDomainTierStatus.PROPOSED:
                match next_:
                    case LegacyDomainTierStatus.APPROVED | LegacyDomainTierStatus.WITHDRAWN:
                        return True
                return False
            case LegacyDomainTierStatus.APPROVED:
                match next_:
                    case LegacyDomainTierStatus.WITHDRAWN:
                        return True
                return False
            case LegacyDomainTierStatus.REJECTED:
                match next_:
                    case LegacyDomainTierStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyDomainTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy domain tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_load(self) -> float:
        return round(float(self.sequence) + self.ceiling, 2)

    def copy(self) -> LegacyDomainTier:
        return LegacyDomainTier(
            code=self.code,
            title=self.title,
            ceiling=self.ceiling,
            checksum=self.checksum,
            column=self.column,
            accuracy=self.accuracy,
            freshness_hours=self.freshness_hours,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_domain_tier(code: str, title: str) -> LegacyDomainTier:
    """Starts a legacy domain tier in status proposed."""
    return LegacyDomainTier(
        code=code,
        title=title,
        ceiling=0.0,
        checksum="",
        column="",
        accuracy=0.0,
        freshness_hours=0,
        sequence=0,
        status=LegacyDomainTierStatus.PROPOSED,
    )


class LegacyDomainTierRule(Protocol):
    """A rule a legacy domain tier must pass. Check returns its problems, or none."""

    def check(self, item: LegacyDomainTier) -> list[str]: ...


@dataclass
class LegacyDomainTierRequiredCodeRule:
    message: str

    def check(self, item: LegacyDomainTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyDomainTierRequiredChecksumRule:
    message: str

    def check(self, item: LegacyDomainTier) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyDomainTierAllowedTitleRule:
    allowed: list[str]

    def check(self, item: LegacyDomainTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is inconsistent"]
        return []


@dataclass
class LegacyDomainTierValidator:
    """Runs every rule of a legacy domain tier."""

    rules: list[LegacyDomainTierRule]

    def validate(self, item: LegacyDomainTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyDomainTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyDomainTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_domain_tier_validator() -> LegacyDomainTierValidator:
    return LegacyDomainTierValidator(
        rules=[LegacyDomainTierRequiredCodeRule(message="legacy domain tier needs a value"), LegacyDomainTierRequiredChecksumRule(message="legacy domain tier needs this field"), LegacyDomainTierAllowedTitleRule(allowed=["batched", "strict", "manual"])],
    )


class LegacyDomainTierStore(Protocol):
    """Keeps legacy domain tiers by code."""

    def find(self, code: str) -> LegacyDomainTier | None: ...

    def save(self, item: LegacyDomainTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyDomainTier]: ...


@dataclass
class MemoryLegacyDomainTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyDomainTier]
    order: list[str]

    def find(self, code: str) -> LegacyDomainTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyDomainTier) -> None:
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

    def list(self) -> list[LegacyDomainTier]:
        out: list[LegacyDomainTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_domain_tier_store() -> LegacyDomainTierStore:
    return MemoryLegacyDomainTierStore(items={}, order=[])


@dataclass
class CachedLegacyDomainTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyDomainTierStore
    entries: dict[str, LegacyDomainTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyDomainTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyDomainTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyDomainTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyDomainTier]:
        return self.inner.list()


def new_cached_legacy_domain_tier_store(
    inner: MemoryLegacyDomainTierStore,
    ttl: int,
    clock: Clock,
) -> LegacyDomainTierStore:
    return CachedLegacyDomainTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class LegacyDomainTierQuery:
    """Selects legacy domain tiers. Empty fields match all."""

    title: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyDomainTier) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyDomainTier]) -> list[LegacyDomainTier]:
        matched: list[LegacyDomainTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_domain_tiers(store: LegacyDomainTierStore, query: LegacyDomainTierQuery) -> list[LegacyDomainTier]:
    return query.apply(store.list())


class LegacyDomainTierAdjuster(Protocol):
    """One step of the legacy domain tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyDomainTier, value: float) -> float: ...


@dataclass
class FlaggedLegacyDomainTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyDomainTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingLegacyDomainTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyDomainTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyDomainTierFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: LegacyDomainTier, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class TieredLegacyDomainTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyDomainTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapLegacyDomainTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyDomainTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumLegacyDomainTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyDomainTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LegacyDomainTierEngine:
    """Runs the legacy domain tier steps in order and keeps a trace of each."""

    steps: list[LegacyDomainTierAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacyDomainTier) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyDomainTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_domain_tier_engine(flags: Registry) -> LegacyDomainTierEngine:
    return LegacyDomainTierEngine(
        steps=[FlaggedLegacyDomainTierAdjuster(flags=flags, flag="legacy-domain-tier-regional", percent=-9.1), RoundingLegacyDomainTierAdjuster(step=0.05), LegacyDomainTierFreshnessHoursOffsetAdjuster(weight=1.8), TieredLegacyDomainTierAdjuster(bounds=[4895.0, 5661.0], rates=[1.04, 1.18]), CapLegacyDomainTierAdjuster(cap=30691.0), MinimumLegacyDomainTierAdjuster(minimum=1.8)],
        trace=[],
        floor=0.4,
        ceiling=86931.1,
    )


@dataclass
class LegacyDomainTierManager:
    """Moves legacy domain tiers through their life cycle and keeps a journal of what it did."""

    store: LegacyDomainTierStore
    validator: LegacyDomainTierValidator
    clock: Clock
    journal: list[str]
    engine: LegacyDomainTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy domain tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyDomainTierStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy domain tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyDomainTierStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy domain tier {code} not found")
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


def new_legacy_domain_tier_manager(
    store: LegacyDomainTierStore,
    clock: Clock,
    flags: Registry,
) -> LegacyDomainTierManager:
    return LegacyDomainTierManager(
        store=store,
        validator=default_legacy_domain_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_domain_tier_engine(flags),
    )


def legacy_domain_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 39764.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 39764.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_legacy_domain_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_legacy_domain_tier(score: float) -> str:
    """Names the band a legacy domain tier score falls in."""
    if score < 31.6:
        return "watch"
    if score < 41.0:
        return "minimal"
    return "low"
