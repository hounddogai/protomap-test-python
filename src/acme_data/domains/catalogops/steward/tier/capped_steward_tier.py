"""Capped steward tiers: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class CappedStewardTierStatus(StrEnum):
    """Where a capped steward tier is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CappedStewardTier:
    """A capped steward tier. Its code is unique within a tenant."""

    code: str
    name: str
    weight: float
    margin: float
    grace_days: int
    sequence: int
    maximum: float
    status: CappedStewardTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedStewardTierStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CappedStewardTierStatus) -> bool:
        match self.status:
            case CappedStewardTierStatus.IDLE:
                match next_:
                    case CappedStewardTierStatus.WARMING | CappedStewardTierStatus.DRAINING:
                        return True
                return False
            case CappedStewardTierStatus.WARMING:
                return next_ == CappedStewardTierStatus.DRAINING
            case CappedStewardTierStatus.READY:
                return next_ == CappedStewardTierStatus.DRAINING or next_ == CappedStewardTierStatus.STOPPED
            case CappedStewardTierStatus.DRAINING:
                match next_:
                    case CappedStewardTierStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedStewardTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped steward tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'capped steward tier'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.sequence) - self.maximum, 2)

    def copy(self) -> CappedStewardTier:
        return CappedStewardTier(
            code=self.code,
            name=self.name,
            weight=self.weight,
            margin=self.margin,
            grace_days=self.grace_days,
            sequence=self.sequence,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_steward_tier(code: str, name: str) -> CappedStewardTier:
    """Starts a capped steward tier in status idle."""
    return CappedStewardTier(
        code=code,
        name=name,
        weight=0.0,
        margin=0.0,
        grace_days=0,
        sequence=0,
        maximum=0.0,
        status=CappedStewardTierStatus.IDLE,
    )


class CappedStewardTierRule(Protocol):
    """A rule a capped steward tier must pass. Check returns its problems, or none."""

    def check(self, item: CappedStewardTier) -> list[str]: ...


@dataclass
class CappedStewardTierWeightRangeRule:
    min: float
    max: float

    def check(self, item: CappedStewardTier) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedStewardTierNameLengthRule:
    max_length: int

    def check(self, item: CappedStewardTier) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedStewardTierMarginRangeRule:
    min: float
    max: float

    def check(self, item: CappedStewardTier) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedStewardTierRequiredNameRule:
    message: str

    def check(self, item: CappedStewardTier) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedStewardTierValidator:
    """Runs every rule of a capped steward tier."""

    rules: list[CappedStewardTierRule]

    def validate(self, item: CappedStewardTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedStewardTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedStewardTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_steward_tier_validator() -> CappedStewardTierValidator:
    return CappedStewardTierValidator(
        rules=[CappedStewardTierWeightRangeRule(min=0.7, max=536.0), CappedStewardTierNameLengthRule(max_length=120), CappedStewardTierMarginRangeRule(min=1.8, max=1755.7), CappedStewardTierRequiredNameRule(message="capped steward tier needs a value")],
    )


class CappedStewardTierStore(Protocol):
    """Keeps capped steward tiers by code."""

    def find(self, code: str) -> CappedStewardTier | None: ...

    def save(self, item: CappedStewardTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedStewardTier]: ...


@dataclass
class MemoryCappedStewardTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedStewardTier]
    order: list[str]

    def find(self, code: str) -> CappedStewardTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedStewardTier) -> None:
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

    def list(self) -> list[CappedStewardTier]:
        out: list[CappedStewardTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_steward_tier_store() -> CappedStewardTierStore:
    return MemoryCappedStewardTierStore(items={}, order=[])


@dataclass
class CachedCappedStewardTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedStewardTierStore
    entries: dict[str, CappedStewardTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedStewardTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedStewardTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedStewardTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedStewardTier]:
        return self.inner.list()


def new_cached_capped_steward_tier_store(
    inner: MemoryCappedStewardTierStore,
    ttl: int,
    clock: Clock,
) -> CappedStewardTierStore:
    return CachedCappedStewardTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CappedStewardTierQuery:
    """Selects capped steward tiers. Empty fields match all."""

    name: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedStewardTier) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedStewardTier]) -> list[CappedStewardTier]:
        matched: list[CappedStewardTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_steward_tiers(
    store: CappedStewardTierStore,
    query: CappedStewardTierQuery,
) -> list[CappedStewardTier]:
    return query.apply(store.list())


class CappedStewardTierStep(Protocol):
    """One step of the capped steward tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedStewardTier, value: float) -> float: ...


@dataclass
class MinimumCappedStewardTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedStewardTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentCappedStewardTierAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedStewardTier, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapCappedStewardTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedStewardTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CappedStewardTierEngine:
    """Runs the capped steward tier steps in order and keeps a trace of each."""

    steps: list[CappedStewardTierStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedStewardTier) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedStewardTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_steward_tier_engine() -> CappedStewardTierEngine:
    return CappedStewardTierEngine(
        steps=[MinimumCappedStewardTierAdjuster(minimum=24.3), PercentCappedStewardTierAdjuster(percent=1.6), CapCappedStewardTierAdjuster(cap=42747.0)],
        trace=[],
        floor=3.9,
        ceiling=72755.1,
    )


def classify_capped_steward_tier(score: float) -> str:
    """Names the band a capped steward tier score falls in."""
    if score < 9.4:
        return "medium"
    if score < 21.6:
        return "elevated"
    return "watch"


def merge_capped_steward_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_capped_steward_tier_code(code: str) -> str:
    """Puts a capped steward tier code in its canonical CST- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CST-"):
        return clean
    return f"CST-{clean.replace(' ', '-')}"


def capped_steward_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600
