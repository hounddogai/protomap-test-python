"""Expectation mappings: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ExpectationMappingStatus(StrEnum):
    """Where a expectation mapping is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ExpectationMapping:
    """A expectation mapping as the expectation team keeps it."""

    code: str
    label: str
    visible: bool
    reviewer: str
    summary: str
    starts_at: int
    contact_email: str
    owner_team: str
    created_at: int
    status: ExpectationMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationMappingStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ExpectationMappingStatus) -> bool:
        match self.status:
            case ExpectationMappingStatus.IDLE:
                match next_:
                    case ExpectationMappingStatus.READY:
                        return True
                return False
            case ExpectationMappingStatus.WARMING:
                match next_:
                    case ExpectationMappingStatus.DRAINING | ExpectationMappingStatus.STOPPED:
                        return True
                return False
            case ExpectationMappingStatus.READY:
                return next_ == ExpectationMappingStatus.STOPPED
            case ExpectationMappingStatus.DRAINING:
                match next_:
                    case ExpectationMappingStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ExpectationMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_total(self) -> float:
        return round(float(self.starts_at) * float(self.created_at), 2)

    def copy(self) -> ExpectationMapping:
        return ExpectationMapping(
            code=self.code,
            label=self.label,
            visible=self.visible,
            reviewer=self.reviewer,
            summary=self.summary,
            starts_at=self.starts_at,
            contact_email=self.contact_email,
            owner_team=self.owner_team,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_expectation_mapping(code: str, label: str) -> ExpectationMapping:
    """Starts a expectation mapping in status idle."""
    return ExpectationMapping(
        code=code,
        label=label,
        visible=False,
        reviewer="",
        summary="",
        starts_at=0,
        contact_email="",
        owner_team="",
        created_at=0,
        status=ExpectationMappingStatus.IDLE,
    )


class ExpectationMappingRule(Protocol):
    """A rule a expectation mapping must pass. Check returns its problems, or none."""

    def check(self, item: ExpectationMapping) -> list[str]: ...


@dataclass
class ExpectationMappingRequiredLabelRule:
    message: str

    def check(self, item: ExpectationMapping) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationMappingReviewerLengthRule:
    max_length: int

    def check(self, item: ExpectationMapping) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationMappingAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ExpectationMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is unknown"]
        return []


@dataclass
class ExpectationMappingRequiredSummaryRule:
    message: str

    def check(self, item: ExpectationMapping) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationMappingStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: ExpectationMapping) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExpectationMappingVisibleGuardRule:
    limit: int

    def check(self, item: ExpectationMapping) -> list[str]:
        if item.visible and item.starts_at > self.limit:
            return [f"starts at {item.starts_at} exceeds {self.limit} while visible"]
        return []


@dataclass
class ExpectationMappingValidator:
    """Runs every rule of a expectation mapping."""

    rules: list[ExpectationMappingRule]

    def validate(self, item: ExpectationMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExpectationMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExpectationMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_expectation_mapping_validator() -> ExpectationMappingValidator:
    return ExpectationMappingValidator(
        rules=[ExpectationMappingRequiredLabelRule(message="expectation mapping needs this field"), ExpectationMappingReviewerLengthRule(max_length=86400), ExpectationMappingAllowedLabelRule(allowed=["batched"]), ExpectationMappingRequiredSummaryRule(message="expectation mapping needs an entry"), ExpectationMappingStartsAtRangeRule(min=80, max=3600), ExpectationMappingVisibleGuardRule(limit=32)],
    )


class ExpectationMappingStore(Protocol):
    """Keeps expectation mappings by code."""

    def find(self, code: str) -> ExpectationMapping | None: ...

    def save(self, item: ExpectationMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExpectationMapping]: ...


@dataclass
class MemoryExpectationMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExpectationMapping]
    order: list[str]

    def find(self, code: str) -> ExpectationMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExpectationMapping) -> None:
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

    def list(self) -> list[ExpectationMapping]:
        out: list[ExpectationMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_expectation_mapping_store() -> ExpectationMappingStore:
    return MemoryExpectationMappingStore(items={}, order=[])


@dataclass
class CachedExpectationMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExpectationMappingStore
    entries: dict[str, ExpectationMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExpectationMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExpectationMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExpectationMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExpectationMapping]:
        return self.inner.list()


def new_cached_expectation_mapping_store(
    inner: MemoryExpectationMappingStore,
    ttl: int,
    clock: Clock,
) -> ExpectationMappingStore:
    return CachedExpectationMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ExpectationMappingQuery:
    """Selects expectation mappings. Empty fields match all."""

    owner_team: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExpectationMapping) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExpectationMapping]) -> list[ExpectationMapping]:
        matched: list[ExpectationMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_expectation_mappings(
    store: ExpectationMappingStore,
    query: ExpectationMappingQuery,
) -> list[ExpectationMapping]:
    return query.apply(store.list())


class ExpectationMappingFactor(Protocol):
    """One step of the expectation mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExpectationMapping, value: float) -> float: ...


@dataclass
class OwnerTeamExpectationMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: ExpectationMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumExpectationMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExpectationMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredExpectationMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExpectationMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapExpectationMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExpectationMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ExpectationMappingEngine:
    """Runs the expectation mapping steps in order and keeps a trace of each."""

    steps: list[ExpectationMappingFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ExpectationMapping) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[ExpectationMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_expectation_mapping_engine() -> ExpectationMappingEngine:
    return ExpectationMappingEngine(
        steps=[OwnerTeamExpectationMappingAdjuster(factors={"east": 1.35}), MinimumExpectationMappingAdjuster(minimum=40.1), TieredExpectationMappingAdjuster(bounds=[7623.0, 9557.0], rates=[0.87, 1.09]), CapExpectationMappingAdjuster(cap=25438.0)],
        trace=[],
        floor=2.8,
        ceiling=39130.3,
    )


def classify_expectation_mapping(score: float) -> str:
    """Names the band a expectation mapping score falls in."""
    if score < 8.7:
        return "critical"
    if score < 83.0:
        return "high"
    return "low"


def probe_expectation_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("expectation-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def expectation_mapping_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def expectation_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
