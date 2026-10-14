"""Fallback domain rules: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class FallbackDomainRuleStatus(StrEnum):
    """Where a fallback domain rule is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackDomainRule:
    """The record of a fallback domain rule and its current status."""

    code: str
    name: str
    approved: bool
    channel: str
    window_days: int
    segment: str
    sequence: int
    checksum: str
    starts_at: int
    status: FallbackDomainRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackDomainRuleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackDomainRuleStatus) -> bool:
        match self.status:
            case FallbackDomainRuleStatus.CREATED:
                return next_ == FallbackDomainRuleStatus.PUBLISHED
            case FallbackDomainRuleStatus.VALIDATED:
                match next_:
                    case FallbackDomainRuleStatus.RETIRED:
                        return True
                return False
            case FallbackDomainRuleStatus.PUBLISHED:
                return next_ == FallbackDomainRuleStatus.RETIRED
        return False

    def move_to(self, next_: FallbackDomainRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback domain rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_volume(self) -> float:
        return round(float(self.window_days) * float(self.starts_at), 2)

    def copy(self) -> FallbackDomainRule:
        return FallbackDomainRule(
            code=self.code,
            name=self.name,
            approved=self.approved,
            channel=self.channel,
            window_days=self.window_days,
            segment=self.segment,
            sequence=self.sequence,
            checksum=self.checksum,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_fallback_domain_rule(code: str, name: str) -> FallbackDomainRule:
    """Starts a fallback domain rule in status created."""
    return FallbackDomainRule(
        code=code,
        name=name,
        approved=False,
        channel="",
        window_days=0,
        segment="",
        sequence=0,
        checksum="",
        starts_at=0,
        status=FallbackDomainRuleStatus.CREATED,
    )


class FallbackDomainRuleRule(Protocol):
    """A rule a fallback domain rule must pass. Check returns its problems, or none."""

    def check(self, item: FallbackDomainRule) -> list[str]: ...


@dataclass
class FallbackDomainRuleCodeLengthRule:
    max_length: int

    def check(self, item: FallbackDomainRule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackDomainRuleStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: FallbackDomainRule) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class FallbackDomainRuleSegmentLengthRule:
    max_length: int

    def check(self, item: FallbackDomainRule) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackDomainRuleAllowedSegmentRule:
    allowed: list[str]

    def check(self, item: FallbackDomainRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.segment) in self.allowed:
            return [f"segment {item.segment} is out of range"]
        return []


@dataclass
class FallbackDomainRuleValidator:
    """Runs every rule of a fallback domain rule."""

    rules: list[FallbackDomainRuleRule]

    def validate(self, item: FallbackDomainRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackDomainRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackDomainRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_domain_rule_validator() -> FallbackDomainRuleValidator:
    return FallbackDomainRuleValidator(
        rules=[FallbackDomainRuleCodeLengthRule(max_length=255), FallbackDomainRuleStartsAtRangeRule(min=32, max=1000), FallbackDomainRuleSegmentLengthRule(max_length=120), FallbackDomainRuleAllowedSegmentRule(allowed=["strict", "primary"])],
    )


class FallbackDomainRuleStore(Protocol):
    """Keeps fallback domain rules by code."""

    def find(self, code: str) -> FallbackDomainRule | None: ...

    def save(self, item: FallbackDomainRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackDomainRule]: ...


@dataclass
class MemoryFallbackDomainRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackDomainRule]
    order: list[str]

    def find(self, code: str) -> FallbackDomainRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackDomainRule) -> None:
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

    def list(self) -> list[FallbackDomainRule]:
        out: list[FallbackDomainRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_domain_rule_store() -> FallbackDomainRuleStore:
    return MemoryFallbackDomainRuleStore(items={}, order=[])


@dataclass
class CachedFallbackDomainRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackDomainRuleStore
    entries: dict[str, FallbackDomainRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackDomainRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackDomainRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackDomainRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackDomainRule]:
        return self.inner.list()


def new_cached_fallback_domain_rule_store(
    inner: MemoryFallbackDomainRuleStore,
    ttl: int,
    clock: Clock,
) -> FallbackDomainRuleStore:
    return CachedFallbackDomainRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackDomainRuleQuery:
    """Selects fallback domain rules. Empty fields match all."""

    channel: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackDomainRule) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackDomainRule]) -> list[FallbackDomainRule]:
        matched: list[FallbackDomainRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_domain_rules(
    store: FallbackDomainRuleStore,
    query: FallbackDomainRuleQuery,
) -> list[FallbackDomainRule]:
    return query.apply(store.list())


class FallbackDomainRuleStep(Protocol):
    """One step of the fallback domain rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackDomainRule, value: float) -> float: ...


@dataclass
class CapFallbackDomainRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackDomainRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ChannelFallbackDomainRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: FallbackDomainRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumFallbackDomainRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackDomainRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FallbackDomainRuleEngine:
    """Runs the fallback domain rule steps in order and keeps a trace of each."""

    steps: list[FallbackDomainRuleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FallbackDomainRule) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackDomainRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_fallback_domain_rule_engine() -> FallbackDomainRuleEngine:
    return FallbackDomainRuleEngine(
        steps=[CapFallbackDomainRuleAdjuster(cap=29549.0), ChannelFallbackDomainRuleAdjuster(factors={"north": 0.83}), MinimumFallbackDomainRuleAdjuster(minimum=42.4)],
        trace=[],
        floor=3.2,
        ceiling=66679.3,
    )


@dataclass
class FallbackDomainRuleManager:
    """Moves fallback domain rules through their life cycle and keeps a journal of what it did."""

    store: FallbackDomainRuleStore
    validator: FallbackDomainRuleValidator
    clock: Clock
    journal: list[str]
    engine: FallbackDomainRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback domain rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackDomainRuleStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback domain rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackDomainRuleStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback domain rule {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_fallback_domain_rule_manager(store: FallbackDomainRuleStore, clock: Clock) -> FallbackDomainRuleManager:
    return FallbackDomainRuleManager(
        store=store,
        validator=default_fallback_domain_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_domain_rule_engine(),
    )


def merge_fallback_domain_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_domain_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def classify_fallback_domain_rule(score: float) -> str:
    """Names the band a fallback domain rule score falls in."""
    if score < 16.4:
        return "minimal"
    if score < 60.6:
        return "high"
    if score < 76.0:
        return "watch"
    if score < 88.3:
        return "critical"
    return "low"
